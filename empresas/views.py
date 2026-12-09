import hashlib
import json
import logging
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import render
from dotenv import dotenv_values

from .models import EmpresaESG, Parceiro


logger = logging.getLogger(__name__)

USER_AGENT = os.environ.get(
    "MAPA_USER_AGENT",
    "ImpactaESG/1.0 (contato: SEU_EMAIL@DOMINIO.COM)",
).strip()


@login_required
def mapa_esg(request):
    return render(request, "guardiao/mapa_esg.html")


def api_empresas(request):
    empresas = EmpresaESG.objects.all()

    setor = request.GET.get("setor")
    estado = request.GET.get("estado")

    if setor:
        empresas = empresas.filter(setor__iexact=setor)

    if estado:
        empresas = empresas.filter(estado__iexact=estado)

    dados = [
        {
            "id": e.id,
            "nome": e.nome,
            "cnpj": e.cnpj,
            "cidade": e.cidade,
            "estado": e.estado,
            "latitude": float(e.latitude),
            "longitude": float(e.longitude),
            "setor": e.setor,
            "evidencias_esg": e.evidencias_esg,
        }
        for e in empresas
    ]

    return JsonResponse({"empresas": dados})


def api_parceiros(request):
    parceiros = Parceiro.objects.all()

    tipo = request.GET.get("tipo")

    if tipo:
        parceiros = parceiros.filter(tipo=tipo)

    dados = [
        {
            "id": p.id,
            "nome": p.nome,
            "tipo": p.tipo,
            "tipo_rotulo": p.get_tipo_display(),
            "cidade": p.cidade,
            "estado": p.estado,
            "latitude": float(p.latitude),
            "longitude": float(p.longitude),
            "produtos": [
                x.strip()
                for x in p.produtos.split(",")
                if x.strip()
            ],
            "aceita_doacao": p.aceita_doacao,
            "contato": p.contato,
            "praticas_esg": p.praticas_esg,
        }
        for p in parceiros
    ]

    return JsonResponse({"parceiros": dados})


# Ultimo recurso quando nenhuma URL configurada funciona (instancias publicas,
# sem chave; sao tentadas em ordem porque costumam ficar instaveis).
OVERPASS_URLS_PUBLICAS = [
    "https://overpass.kumi.systems/api",
    "https://overpass.private.coffee/api",
    "https://overpass-api.de/api",
]


def _ler_configuracao(nome):
    """Le uma variavel do .env local (prioridade) e, se faltar, do ambiente."""
    try:
        local = dotenv_values(Path(settings.BASE_DIR) / ".env")
    except (OSError, UnicodeError):
        local = {}

    valor = str(local.get(nome) or "").strip()
    return valor or os.environ.get(nome, "").strip()


def _overpass_urls():
    """URLs-base do Overpass na ordem em que serao tentadas:

    1. OVERPASS_BASE_URL do .env local (testes locais);
    2. OVERPASS_BASE_URL do ambiente (no Render e a versao online);
    3. OVERPASS_FALLBACK_URL, se definida;
    4. instancias publicas do Overpass.
    """
    candidatas = [
        _ler_configuracao("OVERPASS_BASE_URL"),
        os.environ.get("OVERPASS_BASE_URL", "").strip(),
        _ler_configuracao("OVERPASS_FALLBACK_URL"),
        *OVERPASS_URLS_PUBLICAS,
    ]

    urls = []
    for url in candidatas:
        url = url.rstrip("/")
        if url and url not in urls:
            urls.append(url)
    return urls


LOJAS_FORNECEDORES = {
    "farm": "Fazenda / produtor",
    "greengrocer": "Hortifruti",
    "butcher": "Açougue",
    "seafood": "Peixaria",
    "dairy": "Laticínios",
    "wholesale": "Atacado",
}

TIMEOUT_REQUISICAO = 15
TIMEOUT_OVERPASS = 45

CACHE_RESULTADO = 3600
CACHE_NOMINATIM = 60 * 60 * 24
LIMITE_RESULTADOS = 300

CHAVE_RATE_LIMIT = "overpass_ch:rate_limit"
CHAVE_NOMINATIM_RATE_LIMIT = "nominatim:rate_limit"


class OverpassConfiguracaoError(RuntimeError):
    """Erro quando a URL-base do Overpass.ch não foi configurada."""


class OverpassRateLimitError(RuntimeError):
    """Erro quando o limite de consultas foi atingido."""

    def __init__(self, retry_after=60):
        self.retry_after = retry_after
        super().__init__("Limite de consultas do Overpass.ch atingido.")


class NominatimRateLimitError(RuntimeError):
    """Erro quando o Nominatim limita temporariamente as consultas."""

    def __init__(self, retry_after=60):
        self.retry_after = retry_after
        super().__init__("Limite de consultas do Nominatim atingido.")


def _consultar(url, dados=None, timeout=TIMEOUT_REQUISICAO):
    eh_nominatim = "nominatim.openstreetmap.org" in url.lower()
    chave_cache = None

    if eh_nominatim and dados is None:
        chave_cache = (
            "nominatim:"
            + hashlib.sha256(url.encode("utf-8")).hexdigest()
        )

        resultado_cache = cache.get(chave_cache)
        if resultado_cache is not None:
            return resultado_cache

        if cache.get(CHAVE_NOMINATIM_RATE_LIMIT):
            raise NominatimRateLimitError(60)

    pedido = urllib.request.Request(
        url,
        data=dados,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
            resultado = json.loads(resposta.read().decode("utf-8"))

    except urllib.error.HTTPError as erro:
        if eh_nominatim and erro.code == 429:
            try:
                retry_after = int(erro.headers.get("Retry-After", "60"))
            except (TypeError, ValueError):
                retry_after = 60

            retry_after = max(1, retry_after)

            cache.set(
                CHAVE_NOMINATIM_RATE_LIMIT,
                True,
                timeout=retry_after,
            )

            raise NominatimRateLimitError(retry_after) from erro

        raise

    if chave_cache:
        cache.set(chave_cache, resultado, CACHE_NOMINATIM)

    return resultado


def _geocodificar(q):
    """Nominatim primeiro; se falhar ou limitar, usa o Photon.

    Retorna (lat, lon, nome) ou None se o local não for encontrado.
    Se os dois serviços falharem, relança o erro original do Nominatim.
    """
    erro_original = None

    try:
        geo = _consultar(
            "https://nominatim.openstreetmap.org/search?"
            + urllib.parse.urlencode(
                {"q": q, "format": "jsonv2", "limit": 1}
            )
        )

        if not geo:
            return None

        return (
            float(geo[0]["lat"]),
            float(geo[0]["lon"]),
            geo[0]["display_name"],
        )

    except Exception as erro:  # inclui NominatimRateLimitError
        erro_original = erro
        logger.warning(
            "Nominatim falhou (%s); tentando Photon",
            type(erro).__name__,
        )

    chave = (
        "photon:"
        + hashlib.sha256(q.lower().encode("utf-8")).hexdigest()
    )
    em_cache = cache.get(chave)
    if em_cache:
        return em_cache

    try:
        dados = _consultar(
            "https://photon.komoot.io/api/?"
            + urllib.parse.urlencode({"q": q, "limit": 1})
        )

        itens = dados.get("features", [])
        if not itens:
            return None

        lon, lat = itens[0]["geometry"]["coordinates"]
        props = itens[0].get("properties", {})

        nome = ", ".join(
            x
            for x in [
                props.get("name"),
                props.get("city"),
                props.get("state"),
                props.get("country"),
            ]
            if x
        )

        resultado = (float(lat), float(lon), nome or q)
        cache.set(chave, resultado, CACHE_NOMINATIM)
        return resultado

    except Exception:
        logger.exception("Photon também falhou para %r", q)
        raise erro_original


def _chave_rate_limit(url):
    return f"{CHAVE_RATE_LIMIT}:{hashlib.sha256(url.encode('utf-8')).hexdigest()[:12]}"


def _overpass_em(overpass_base_url, consulta):
    """Faz a consulta em UMA URL-base (a chave, se houver, ja vem nela)."""
    chave_limite = _chave_rate_limit(overpass_base_url)

    if cache.get(chave_limite):
        raise OverpassRateLimitError(60)

    url = f"{overpass_base_url}/interpreter"
    corpo = urllib.parse.urlencode({"data": consulta}).encode("utf-8")

    try:
        dados = _consultar(url, corpo, timeout=TIMEOUT_OVERPASS)

    except urllib.error.HTTPError as erro:
        if erro.code == 429:
            try:
                retry_after = int(erro.headers.get("Retry-After", "60"))
            except (TypeError, ValueError):
                retry_after = 60

            retry_after = max(1, retry_after)
            cache.set(chave_limite, True, timeout=retry_after)
            raise OverpassRateLimitError(retry_after) from erro

        if erro.code == 401:
            raise OverpassConfiguracaoError(
                "O Overpass.ch não reconheceu a chave. "
                "Confira a variável de ambiente OVERPASS_BASE_URL."
            ) from erro

        raise

    remark = str(dados.get("remark", "")).lower()

    if "timed out" in remark or "out of memory" in remark:
        raise TimeoutError(dados["remark"])

    return dados


def _overpass(consulta):
    """Tenta cada URL de _overpass_urls() ate uma responder."""
    ultimo_erro = None
    limites = []

    for url in _overpass_urls():
        try:
            logger.info("Consultando o Overpass em %s", urllib.parse.urlsplit(url).netloc)
            return _overpass_em(url, consulta)

        except OverpassRateLimitError as erro:
            limites.append(erro)
            ultimo_erro = erro
        except Exception as erro:
            logger.warning(
                "Overpass indisponivel em %s (%s); tentando a proxima URL",
                urllib.parse.urlsplit(url).netloc,
                type(erro).__name__,
            )
            ultimo_erro = erro

    # Todas falharam: se todas estavam limitadas, avisa o tempo de espera
    if limites and ultimo_erro in limites:
        raise OverpassRateLimitError(min(e.retry_after for e in limites))
    raise ultimo_erro


def _classificar(tags):
    loja = tags.get("shop")
    local = tags.get("amenity")

    if loja in LOJAS_FORNECEDORES:
        return "fornecedor", LOJAS_FORNECEDORES[loja]

    if local == "marketplace":
        return "fornecedor", "Feira / mercado"

    if local == "place_of_worship":
        igreja = tags.get("religion") == "christian"
        return "doacao", "Igreja" if igreja else "Local de culto"

    if local == "social_facility":
        if tags.get("social_facility") == "food_bank":
            return "doacao", "Banco de alimentos"

        return "doacao", "Instituição social"

    if local == "community_centre":
        return "doacao", "Centro comunitário"

    return None, None


def _endereco(tags):
    rua = " ".join(
        p
        for p in [
            tags.get("addr:street"),
            tags.get("addr:housenumber"),
        ]
        if p
    )

    partes = [
        rua,
        tags.get("addr:suburb"),
        tags.get("addr:city"),
    ]

    return ", ".join(p for p in partes if p)


@login_required
def api_locais(request):
    q = request.GET.get("q", "").strip()
    insumo = request.GET.get("insumo", "").strip().lower()

    if not q:
        return JsonResponse(
            {"erro": "Informe um local."},
            status=400,
        )

    try:
        raio = int(request.GET.get("raio", 2000))
    except (ValueError, TypeError):
        raio = 2000

    raio = max(500, min(raio, 20000))

    bruto = f"{q.lower()}|{raio}|{insumo}"
    chave = (
        "locais:overpass_ch:"
        + hashlib.md5(bruto.encode("utf-8")).hexdigest()
    )

    resultado = cache.get(chave)
    if resultado is not None:
        return JsonResponse(resultado)

    # Primeiro, encontra as coordenadas (Nominatim, com Photon de reserva).
    try:
        achado = None

        # Coordenadas enviadas pelo navegador (geocodificadas no cliente
        # quando o servidor não consegue acessar Nominatim/Photon).
        try:
            lat_cli = float(request.GET.get("lat", ""))
            lon_cli = float(request.GET.get("lon", ""))
            if -90 <= lat_cli <= 90 and -180 <= lon_cli <= 180:
                achado = (
                    lat_cli,
                    lon_cli,
                    request.GET.get("nome", "").strip()[:200] or q,
                )
        except (TypeError, ValueError):
            pass

        if achado is None:
            achado = _geocodificar(q)

        if not achado:
            return JsonResponse(
                {"erro": "Local não encontrado."},
                status=404,
            )

        lat, lon, nome_centro = achado

    except NominatimRateLimitError as erro:
        resposta = JsonResponse(
            {
                "erro": (
                    "O serviço de localização está temporariamente "
                    "limitando as consultas. Tente novamente em "
                    f"{erro.retry_after} segundos."
                )
            },
            status=503,
        )
        resposta["Retry-After"] = str(erro.retry_after)
        return resposta

    except Exception:
        logger.exception("Falha ao localizar %r", q)

        return JsonResponse(
            {
                "erro": (
                    "Não foi possível localizar "
                    "esse endereço agora. Tente novamente."
                )
            },
            status=502,
        )

    consulta = f"""
    [out:json][timeout:25];
    (
      nwr(around:{raio},{lat},{lon})
        ["shop"~"^(farm|greengrocer|butcher|seafood|dairy|wholesale)$"];

      nwr(around:{raio},{lat},{lon})
        ["amenity"~"^(marketplace|place_of_worship|social_facility|community_centre)$"];
    );
    out center {LIMITE_RESULTADOS + 1};
    """

    try:
        dados = _overpass(consulta)

    except OverpassConfiguracaoError as erro:
        logger.error("Configuração do Overpass.ch: %s", erro)
        return JsonResponse({"erro": str(erro)}, status=503)

    except OverpassRateLimitError as erro:
        resposta = JsonResponse(
            {
                "erro": (
                    "O limite temporário de consultas foi atingido. "
                    f"Tente novamente em {erro.retry_after} segundos."
                )
            },
            status=429,
        )
        resposta["Retry-After"] = str(erro.retry_after)
        return resposta

    except urllib.error.HTTPError as erro:
        logger.error(
            "Erro HTTP na consulta ao Overpass.ch: %s",
            erro.code,
        )
        return JsonResponse(
            {
                "erro": (
                    "O serviço Overpass.ch retornou um erro "
                    f"(HTTP {erro.code}). Tente novamente mais tarde."
                )
            },
            status=502,
        )

    except Exception as erro:
        logger.error(
            "Falha na busca de locais para %r (%s)",
            q,
            type(erro).__name__,
        )
        return JsonResponse(
            {
                "erro": (
                    "O serviço de mapas não respondeu "
                    "corretamente. Tente novamente em alguns minutos."
                )
            },
            status=502,
        )

    todos = dados.get("elements", [])
    limite_atingido = len(todos) > LIMITE_RESULTADOS
    elementos = todos[:LIMITE_RESULTADOS]

    locais = []
    ids_encontrados = set()

    for el in elementos:
        tags = el.get("tags", {})
        categoria, tipo = _classificar(tags)
        ponto = el if "lat" in el else el.get("center")

        if not categoria or not ponto:
            continue

        nome = tags.get("name") or tipo

        if insumo and categoria == "fornecedor":
            texto_busca = (
                f"{nome} {tipo} "
                f"{tags.get('description', '')} "
                f"{tags.get('craft', '')}"
            ).lower()

            if insumo not in texto_busca:
                continue

        identificador = f'{el["type"]}{el["id"]}'

        if identificador in ids_encontrados:
            continue

        ids_encontrados.add(identificador)

        locais.append(
            {
                "id": identificador,
                "nome": nome,
                "categoria": categoria,
                "tipo": tipo,
                "latitude": ponto["lat"],
                "longitude": ponto["lon"],
                "endereco": _endereco(tags),
                "telefone": tags.get("phone", ""),
                "site": tags.get("website", ""),
            }
        )

    avisos = []

    if limite_atingido:
        avisos.append(
            "A consulta atingiu o limite de resultados. "
            "Reduza o raio para ver resultados mais detalhados."
        )

    resultado = {
        "centro": {
            "nome": nome_centro,
            "latitude": lat,
            "longitude": lon,
            "raio": raio,
        },
        "locais": locais,
        "limites": {
            "fornecedores": limite_atingido,
            "doacao": limite_atingido,
            "limite_por_consulta": LIMITE_RESULTADOS,
        },
        "aviso": " ".join(avisos),
    }

    cache.set(chave, resultado, CACHE_RESULTADO)
    return JsonResponse(resultado)