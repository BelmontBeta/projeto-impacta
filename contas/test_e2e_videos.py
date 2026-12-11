# E2E por funcionalidade: cada teste cobre UMA funcionalidade e grava um video
# de ~2 minutos da tela, com uma bolinha que simula o mouse e uma barra
# embaixo mostrando a etapa e o que esta sendo feito.
#
# Rodar um:    set RODAR_SELENIUM=1 && python manage.py test contas.test_e2e_videos.VideosE2E.test_01_diagnostico
# Rodar todos: set RODAR_SELENIUM=1 && python manage.py test contas.test_e2e_videos
# Diagnostico rapido (sem video, sem pausas): set SEM_VIDEO=1
# Os videos saem em videos_e2e/ (requer ffmpeg no PATH; Windows: gdigrab).
# Sem ffmpeg o teste roda normalmente, apenas sem gravar.

import os
import re
import shutil
import subprocess
import sys
import time
import unittest

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

import contas.tests as base
from contas.tests import EMAIL, NOME, SENHA, User

PASTA_VIDEOS = "videos_e2e"
DURACAO_ALVO = 120  # segundos
SEM_VIDEO = bool(os.environ.get("SEM_VIDEO"))  # diagnostico rapido
TELA_CHEIA = bool(os.environ.get("TELA_CHEIA"))  # Chrome maximizado, gravando so a area dele


def _area_de_trabalho():
    """(x, y, largura, altura) da tela sem a barra de tarefas, em pixels reais."""
    try:
        import ctypes
        from ctypes import wintypes

        ctypes.windll.user32.SetProcessDPIAware()
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
        return r.left, r.top, (r.right - r.left) // 2 * 2, (r.bottom - r.top) // 2 * 2
    except Exception:
        return 0, 0, 1920, 1040


if TELA_CHEIA:
    OFFSET_X, OFFSET_Y, LARGURA, ALTURA = _area_de_trabalho()
else:
    OFFSET_X, OFFSET_Y, LARGURA, ALTURA = 0, 0, 1280, 720

# Fator de velocidade por teste (multiplica todas as pausas). Ajustado para
# o video ficar proximo de DURACAO_ALVO; o que sobrar vira pausa final.
VELOCIDADES = {
    "test_01_diagnostico_e_plano": 0.8,
    "test_02_painel_e_registro_de_gastos": 1.0,
    "test_03_mapa_fornecedores": 1.0,
    "test_04_passaporte_de_sabores": 1.0,
}

# Bolinha do "mouse" + barra de legenda. Injetado em toda pagina nova; a
# posicao da bolinha e o texto da barra sobrevivem a navegacao (sessionStorage).
OVERLAY_JS = r"""
(function () {
  if (window.__e2e) return;
  const css = `
  #e2e-bola{position:fixed;left:0;top:0;width:26px;height:26px;margin:-13px 0 0 -13px;
    border-radius:50%;background:rgba(229,57,53,.88);border:3px solid #fff;
    box-shadow:0 0 0 2px rgba(229,57,53,.55),0 4px 12px rgba(0,0,0,.35);
    z-index:2147483647;pointer-events:none;
    transition:left .55s cubic-bezier(.4,0,.2,1),top .55s cubic-bezier(.4,0,.2,1),transform .12s}
  #e2e-bola.sem{transition:none}
  #e2e-bola.clique{transform:scale(.6)}
  .e2e-onda{position:fixed;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;
    border:3px solid #e53935;z-index:2147483646;pointer-events:none;
    animation:e2e-onda .6s ease-out forwards}
  @keyframes e2e-onda{to{transform:scale(4.5);opacity:0}}
  #e2e-barra{position:fixed;left:0;right:0;bottom:0;height:56px;background:rgba(15,23,42,.95);
    color:#fff;font:600 16px/1 system-ui,'Segoe UI',sans-serif;display:flex;align-items:center;
    gap:16px;padding:0 20px;z-index:2147483647;pointer-events:none;box-sizing:border-box}
  #e2e-barra .etapa{background:#22c55e;color:#052e16;padding:9px 16px;border-radius:999px;white-space:nowrap}
  #e2e-barra .acao{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500}
  #e2e-prog{position:absolute;left:0;top:0;height:4px;background:#22c55e;transition:width .4s}`;
  const est = () => { try { return JSON.parse(sessionStorage.getItem('e2e') || '{}'); } catch (e) { return {}; } };
  const salvar = (p) => sessionStorage.setItem('e2e', JSON.stringify(Object.assign(est(), p)));
  let bola, barra, etapaEl, acaoEl, progEl;
  function montar() {
    if (document.getElementById('e2e-bola')) return;
    const st = document.createElement('style'); st.textContent = css;
    bola = document.createElement('div'); bola.id = 'e2e-bola'; bola.className = 'sem';
    barra = document.createElement('div'); barra.id = 'e2e-barra';
    progEl = document.createElement('div'); progEl.id = 'e2e-prog';
    etapaEl = document.createElement('span'); etapaEl.className = 'etapa';
    acaoEl = document.createElement('span'); acaoEl.className = 'acao';
    barra.append(progEl, etapaEl, acaoEl);
    document.documentElement.append(st, bola, barra);
    const s = est();
    bola.style.left = (s.x ?? innerWidth / 2) + 'px';
    bola.style.top = (s.y ?? innerHeight / 2) + 'px';
    etapaEl.textContent = s.etapa || 'Teste E2E';
    acaoEl.textContent = s.acao || '';
    progEl.style.width = (s.prog || 0) + '%';
    requestAnimationFrame(() => requestAnimationFrame(() => bola.classList.remove('sem')));
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', montar); else montar();
  window.__e2e = {
    mover(x, y) { montar(); bola.style.left = x + 'px'; bola.style.top = y + 'px'; salvar({x, y}); },
    clique() {
      montar(); bola.classList.add('clique'); setTimeout(() => bola.classList.remove('clique'), 160);
      const o = document.createElement('div'); o.className = 'e2e-onda';
      o.style.left = bola.style.left; o.style.top = bola.style.top;
      document.documentElement.append(o); setTimeout(() => o.remove(), 650);
    },
    legenda(etapa, acao, prog) {
      montar(); etapaEl.textContent = etapa; acaoEl.textContent = acao;
      if (prog != null) progEl.style.width = prog + '%';
      salvar({etapa, acao, prog: prog ?? est().prog});
    },
    rolar(destino) { window.scrollTo({top: destino === 'fim' ? document.body.scrollHeight : 0, behavior: 'smooth'}); },
  };
})();
"""


@unittest.skipUnless(
    os.environ.get("RODAR_SELENIUM"),
    "defina RODAR_SELENIUM=1 para rodar os testes do Chrome",
)
class VideosE2E(base.SistemaCompletoE2ETest):
    # Desativa o teste monolitico herdado: aqui so rodam os testes por funcionalidade
    test_fluxo_completo_sistema = None

    # ---------------------------------------------------------------- setup
    def setUp(self):
        for fluxo in (sys.stdout, sys.stderr):
            try:
                fluxo.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
        base.VELOCIDADE = 0.15 if SEM_VIDEO else float(
            os.environ.get("VELOCIDADE") or VELOCIDADES.get(self._testMethodName, 1.0)
        )
        opts = webdriver.ChromeOptions()
        opts.set_capability("unhandledPromptBehavior", "accept")
        opts.add_argument("--disable-infobars")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("prefs", {"credentials_enable_service": False, "profile.password_manager_enabled": False})
        opts.add_argument("--force-device-scale-factor=1")
        self.browser = webdriver.Chrome(options=opts)
        self.browser.implicitly_wait(0)
        if TELA_CHEIA:
            self.browser.maximize_window()  # ocupa toda a area de trabalho
            self._fixar_chrome_na_frente()
        else:
            self.browser.set_window_rect(0, 0, LARGURA, ALTURA)
        self.browser.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument", {"source": OVERLAY_JS}
        )
        self.wait = WebDriverWait(self.browser, 10)
        self.falhas = []
        self.diag_pk = None
        self.senha_atual = SENHA
        self._etapa_txt = "Preparação"
        self._prog = 0
        os.makedirs(base.PASTA_DEBUG, exist_ok=True)
        os.makedirs(PASTA_VIDEOS, exist_ok=True)
        self._ffmpeg = None
        self._inicio = time.time()

    def tearDown(self):
        try:
            falta = DURACAO_ALVO - (time.time() - self._inicio)
            print(f"    duracao do teste: {time.time() - self._inicio:.0f}s")
            if SEM_VIDEO:
                pass
            elif falta > 0:
                time.sleep(min(falta, 6))  # so uma pausa curta no fim: nada de tela parada
            else:
                print(f"    AVISO: video ficou {-falta:.0f}s acima de {DURACAO_ALVO}s")
        finally:
            self._parar_gravacao()
            self.browser.quit()

    # ------------------------------------------------------------ gravacao
    def _fixar_chrome_na_frente(self):
        """Deixa a janela do Chrome do teste sempre no topo, para que outros
        apps (WhatsApp etc.) que ganhem foco nao apareçam na gravacao."""
        try:
            import ctypes
            from ctypes import wintypes

            pid_driver = self.browser.service.process.pid
            saida = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid_driver}\").ProcessId"],
                capture_output=True, text=True, timeout=20,
            ).stdout.split()
            pids = {int(x) for x in saida if x.isdigit()}
            user32 = ctypes.windll.user32
            achadas = []

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def varrer(hwnd, _):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value in pids and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
                    achadas.append(hwnd)
                return True

            user32.EnumWindows(varrer, 0)
            for hwnd in achadas:
                user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002)  # TOPMOST, sem mover/redimensionar
            print(f"    Chrome fixado no topo ({len(achadas)} janela)")
        except Exception as erro:  # nunca derruba o teste
            print(f"    AVISO: nao consegui fixar o Chrome no topo: {erro}")

    def _iniciar_gravacao(self):
        self._ffmpeg = None
        self._inicio = time.time()
        if SEM_VIDEO or not shutil.which("ffmpeg"):
            if not SEM_VIDEO:
                print("    AVISO: ffmpeg nao encontrado, rodando sem gravar")
            return
        self.arquivo = os.path.join(PASTA_VIDEOS, f"{self._testMethodName}{'_tela-cheia' if TELA_CHEIA else ''}.mp4")
        self._ffmpeg = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "gdigrab", "-framerate", "15",
                "-offset_x", str(OFFSET_X), "-offset_y", str(OFFSET_Y),
                "-video_size", f"{LARGURA}x{ALTURA}", "-i", "desktop",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-pix_fmt", "yuv420p", self.arquivo,
            ],
            stdin=subprocess.PIPE,
        )
        time.sleep(1.5)
        self._inicio = time.time()

    def _parar_gravacao(self):
        if not self._ffmpeg:
            return
        try:
            self._ffmpeg.communicate(b"q", timeout=30)
        except Exception:
            self._ffmpeg.kill()
        print(f"    video: {self.arquivo} ({time.time() - self._inicio:.0f}s)")

    # --------------------------------------------- bolinha e barra de legenda
    def _js(self, script, *args):
        try:
            return self.browser.execute_script(script, *args)
        except Exception:
            return None

    def legenda(self, acao):
        self._js(
            "window.__e2e && __e2e.legenda(arguments[0], arguments[1], arguments[2]);",
            self._etapa_txt, acao, self._prog,
        )

    def _descricao(self, el):
        try:
            if el.get_attribute("type") == "password":
                return "campo de senha"
            return (
                el.get_attribute("aria-label") or el.text or el.get_attribute("placeholder")
                or el.get_attribute("name") or el.get_attribute("id") or el.tag_name
            ).strip().replace("\n", " ")[:60]
        except Exception:
            return "elemento"

    def _realcar(self, el):
        super()._realcar(el)  # contorno vermelho + rolagem
        self._js(
            """const el = arguments[0], r = el.getBoundingClientRect();
               const t = (el.type || '').toLowerCase();
               const campoTexto = el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' ||
                   (el.tagName === 'INPUT' && !['checkbox','radio','submit','button','image'].includes(t));
               // Campo de texto: a bolinha fica no canto direito, fora do texto digitado
               if (campoTexto) window.__e2e && __e2e.mover(r.right - 14, r.bottom - 6);
               else window.__e2e && __e2e.mover(r.left + Math.min(r.width / 2, 120), r.top + r.height / 2);""",
            el,
        )
        if not SEM_VIDEO:
            time.sleep(0.65)  # tempo da bolinha chegar ate o elemento

    def clicar(self, el, pausa=0.5):
        self.legenda(f"Clicando em «{self._descricao(el)}»")
        self._realcar(el)
        self._js("window.__e2e && __e2e.clique();")
        self.passo_lento(pausa * 0.5)
        # Formas SVG (marcadores do mapa) nao tem .click(): dispara o evento
        self.browser.execute_script(
            "const e = arguments[0];"
            "if (typeof e.click === 'function') e.click();"
            "else e.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));",
            el,
        )
        self.passo_lento(pausa)

    def digitar(self, el, valor):
        mascarar = el.get_attribute("type") == "password"
        self.legenda(f"Digitando «{'•' * len(valor) if mascarar else valor}» em {self._descricao(el)}")
        super().digitar(el, valor)

    def definir_valor(self, el, valor):
        self.legenda(f"Preenchendo «{valor}»")
        super().definir_valor(el, valor)

    def selecionar(self, el, valor=None, texto=None):
        self.legenda(f"Escolhendo a opção «{texto or valor}»")
        super().selecionar(el, valor=valor, texto=texto)

    def ir(self, caminho, pausa=1.0):
        self.legenda(f"Abrindo {caminho}")  # fica salvo e reaparece na pagina nova
        super().ir(caminho, pausa)

    def assert_texto(self, texto, msg=None):
        self.legenda(f"Verificando na tela: «{texto}»")
        super().assert_texto(texto, msg)

    def assert_html(self, texto, msg=None):
        self.legenda(f"Verificando na página: «{texto}»")
        super().assert_html(texto, msg)

    def rolar_pagina(self):
        """Desce e volta ao topo suavemente, para mostrar a pagina inteira."""
        self.legenda("Rolando a página para mostrar o conteúdo")
        self._js("window.__e2e && __e2e.rolar('fim');")
        self.passo_lento(1.4)
        self._js("window.__e2e && __e2e.rolar('topo');")
        self.passo_lento(1.0)

    # -------------------------------------------------------------- roteiro
    def _rodar(self, roteiro):
        """roteiro = [(rotulo, funcao, exige_login), ...]"""
        total = len(roteiro)
        for i, (rotulo, funcao, exige_login) in enumerate(roteiro, start=1):
            self._etapa_txt = f"Etapa {i}/{total} · {rotulo}"
            self._prog = round((i - 1) / total * 100)
            self.legenda("Iniciando…")
            self.tentar(rotulo, funcao, exige_login=exige_login)
        self._prog = 100
        self._etapa_txt = f"Concluído · {total} etapas"
        self.legenda("✔ Funcionalidade testada com sucesso" if not self.falhas
                     else f"✖ Falhas: {', '.join(self.falhas)}")
        self.passo_lento(2)
        self.assertEqual(self.falhas, [], f"Etapas com falha: {', '.join(self.falhas)}")

    # ------------------------------------------------------------- usuarios
    def _criar_usuario_e_logar(self, inicio="/guardiao/boas-vindas/"):
        """Cria a conta e entra por cookie de sessao (nao aparece no video)."""
        from django.test import Client

        usuario = User.objects.create_user(
            username=EMAIL, email=EMAIL, password=SENHA, first_name=NOME
        )
        cliente = Client()
        cliente.force_login(usuario)
        self.browser.get(self.url("/acesso/"))
        self.browser.add_cookie(
            {"name": "sessionid", "value": cliente.cookies["sessionid"].value, "path": "/"}
        )
        self.browser.get(self.url(inicio))
        self.passo_lento(0.5)
        self._iniciar_gravacao()  # o video comeca ja na funcionalidade

    def _criar_diagnostico_ruim(self):
        """Diagnostico com notas baixas (gera varias missoes) direto no banco."""
        from contas.demo import _criar_diagnostico
        from guardiao.esg.perguntas import perguntas
        from guardiao.models import Diagnostico

        usuario = User.objects.get(email=EMAIL)
        _criar_diagnostico(usuario, {p["id"]: i % 2 for i, p in enumerate(perguntas)}, 0)
        self.diag_pk = Diagnostico.objects.filter(usuario=usuario).latest("criado_em").pk

    # ------------------- etapas atualizadas para o layout atual do site
    def etapa_boas_vindas(self):
        self.ir("/gastos/painel/")
        self.ir("/guardiao/boas-vindas/")
        self.assertTrue(self.existe("#slide-diagnostico.ativo"))
        self.assert_texto("Descubra como seu restaurante")

        botao = self.esperar_xpath("//button[contains(., 'Como funciona')]")
        self.clicar(botao, pausa=1.0)
        self.assertTrue(self.esperar("#comoFunciona").is_displayed())
        self.assert_texto("16 perguntas")
        self.clicar(botao, pausa=1.0)
        self.assertFalse(self.esperar("#comoFunciona", visivel=False).is_displayed())

        self.ir("/gastos/painel/", pausa=0.5)
        self.ir("/guardiao/boas-vindas/#metas")
        self.assertTrue(self.existe("#slide-metas.ativo"), "Aba #metas nao abriu")
        self.assert_texto("Reduzir desperdício")

        self.ir("/gastos/painel/", pausa=0.5)
        self.ir("/guardiao/boas-vindas/#qrcode")
        self.assertTrue(self.existe("#slide-qrcode.ativo"), "Aba #qrcode nao abriu")
        self.assert_texto("Acessar Passaporte de Sabores")

        self.ir("/guardiao/boas-vindas/")
        for trecho, texto in [
            ("/gastos/painel/", "Painel da cozinha"),
            ("/guardiao/fornecedores/", "Fornecedores de insumos e pontos de doação"),
            ("/guardiao/boas-vindas/", "Descubra como seu restaurante"),
        ]:
            self.clicar(self.esperar(f".g-menu a[href='{trecho}']"), pausa=1.0)
            self.esperar_url(trecho)
            self.assert_texto(texto)

    PALAVRAS_EVITADAS = ("preto", "preta", "negro", "negra", "escrav", "racis", "senzala")

    def _marcador_com_nome_neutro(self, marcadores, posicao=0.5):
        """Devolve um marcador cujo popup nao tem nome sensivel (ex.: 'dos Homens
        Pretos'). Testa em segredo: esconde a camada de popups durante a sonda."""
        self.browser.execute_script(
            "let st = document.getElementById('__sonda');"
            "if (!st) { st = document.createElement('style'); st.id='__sonda';"
            " st.textContent='.leaflet-popup-pane{visibility:hidden !important}';"
            " document.head.appendChild(st); }"
        )
        try:
            meio = int(len(marcadores) * posicao)
            ordem = sorted(range(len(marcadores)), key=lambda i: abs(i - meio))
            for i in ordem[:60]:
                m = marcadores[i]
                self.browser.execute_script(
                    "arguments[0].dispatchEvent(new MouseEvent('click',"
                    "{bubbles:true,cancelable:true,view:window}));", m)
                texto = self.browser.execute_script(
                    "const p=document.querySelector('.leaflet-popup-content');"
                    "return p ? p.textContent.toLowerCase() : '';")
                if texto and not any(w in texto for w in self.PALAVRAS_EVITADAS):
                    self.browser.execute_script(
                        "const b=document.querySelector('.leaflet-popup-close-button');"
                        "if (b) b.click();")
                    return m
            raise AssertionError("Nenhum marcador com nome neutro encontrado")
        finally:
            self.browser.execute_script(
                "const st=document.getElementById('__sonda'); if (st) st.remove();"
                "const b=document.querySelector('.leaflet-popup-close-button'); if (b) b.click();")

    def etapa_mapa(self):
        """Mapa de fornecedores/doacoes: busca de verdade, resultados e filtros.
        Fica na tela do mapa ate o fim (sem abrir paginas de API)."""
        self.ir("/guardiao/fornecedores/")
        self.assert_texto("Fornecedores de insumos e pontos de doação")
        self.assertTrue(self.existe("#mapa"))

        # Busca vazia -> pede um local
        self.clicar(self.esperar("#botao-buscar"), pausa=1.0)
        self.wait.until(lambda d: "Digite uma cidade" in d.find_element(By.ID, "contador").text)

        # Filtros: abre o painel, desliga e religa todas as caixinhas
        caixas = ["chk-fornecedor", "chk-doacao", "chk-banco", "chk-social",
                  "chk-comunitario", "chk-igreja", "chk-parceiro"]
        self.clicar(self.esperar("#botao-filtros"), pausa=1.0)
        self.assertIn("aberto", self.esperar("#painel-filtros", visivel=False).get_attribute("class"))
        for chk in caixas:
            self.assertTrue(self.esperar(f"#{chk}", visivel=False).is_selected(),
                            f"{chk} deveria comecar marcada")
        for chk in caixas:
            self.clicar(self.esperar(f"#{chk}", visivel=False), pausa=0.3)
        for chk in caixas:
            self.clicar(self.esperar(f"#{chk}", visivel=False), pausa=0.2)

        # Buscas reais, variando distancia e lugar, abrindo um marcador em cada
        buscas = [
            ("Recife", "10000", "10 KM", 0.5),
            ("João Pessoa", "15000", "15 KM", 0.2),
            ("Olinda", "20000", "20 KM", 0.5),
            ("Caruaru", "10000", "10 KM", 0.4),
            ("Recife", "2000", "2 KM", 0.6),
        ]
        for local, raio, rotulo, posicao in buscas:
            self._buscar_no_mapa(local, raio, rotulo)
            self._abrir_um_marcador(posicao)
        self.assertTrue(self.existe(".leaflet-container"))

        # Filtro de igrejas: desliga e religa, vendo o mapa mudar
        for _ in range(2):
            self.clicar(self.esperar("#chk-igreja", visivel=False), pausa=1.5)
        self.assertTrue(self.existe(".leaflet-container"))

    def _buscar_no_mapa(self, local, raio, rotulo):
        self.digitar(self.esperar("#campo-busca"), local)
        self.selecionar(self.esperar("#campo-raio"), valor=raio, texto=rotulo)
        self.assertEqual(self.esperar("#campo-raio").get_attribute("value"), raio)
        self.passo_lento(1.5)  # deixa a distancia escolhida visivel no campo
        self.clicar(self.esperar("#botao-buscar"), pausa=0.5)

        def texto_contador(d):
            return d.find_element(By.ID, "contador").text

        try:
            WebDriverWait(self.browser, 90).until(
                lambda d: "ponto(s) de doação" in texto_contador(d)
                or "Nenhum" in texto_contador(d)
                or any(p in texto_contador(d).lower() for p in ("erro", "indispon", "não foi possível", "tente novamente", "limite", "configure"))
            )
        except TimeoutException:
            raise AssertionError("A busca do mapa nunca terminou")
        resultado = texto_contador(self.browser)
        print(f"      Mapa respondeu ({local}, {rotulo}): {resultado!r}")
        self.assertIn("ponto(s) de doação", resultado, f"A busca deveria trazer resultados, mas: {resultado!r}")
        self.assertIn(local, resultado)
        self.passo_lento(1.5)

    def _abrir_um_marcador(self, posicao):
        """Clica em um marcador de nome neutro (sondado em segredo, sem aparecer no video)."""
        marcadores = self.todos(".leaflet-interactive")
        self.assertTrue(marcadores, "Nenhum marcador apareceu no mapa")
        escolhido = self._marcador_com_nome_neutro(marcadores, posicao)
        self.clicar(escolhido, pausa=1.5)
        self.assertTrue(self.existe(".leaflet-popup"), "O popup do marcador nao abriu")
        self.passo_lento(2)

    # ---------------------------------------------------------------- testes
    # Perguntas do diagnostico: as 3 primeiras em ritmo normal, o resto acelerado
    VELOCIDADE_RAPIDA = 0.06

    def _numero_pergunta(self):
        n = super()._numero_pergunta()
        if getattr(self, "_perguntas_aceleradas", False) and n == 2:
            self._vistas_p2 = getattr(self, "_vistas_p2", 0) + 1
            if self._vistas_p2 == 2:  # depois do teste de "pular direto"
                self._tentar_clicar_pergunta_bloqueada()
        if getattr(self, "_perguntas_aceleradas", False) and n is not None and n >= 4:
            base.VELOCIDADE = min(self._velocidade_normal, self.VELOCIDADE_RAPIDA)
        return n

    def _tentar_clicar_pergunta_bloqueada(self):
        """Estando na pergunta 2, clica na ultima da barra lateral: nao pode abrir."""
        ultimo = self.esperar(".quiz-lista li:last-child .quiz-item", visivel=False)
        self.browser.execute_script("arguments[0].scrollIntoView({block:'center'});", ultimo)
        self.clicar(ultimo, pausa=1.5)
        self.assertEqual(self._numero_pergunta_atual(), 2, "Nao deveria sair da pergunta 2")
        self.assertEqual(ultimo.tag_name.lower(), "div", "Pergunta futura nao deveria ser um link")

    def _numero_pergunta_atual(self):
        m = re.search(r"/pergunta/(\d+)/", self.browser.current_url)
        return int(m.group(1)) if m else None

    def etapa_diagnostico_1(self):
        self._velocidade_normal = base.VELOCIDADE
        self._perguntas_aceleradas = True
        self._vistas_p2 = 0
        try:
            super().etapa_diagnostico_1()
        finally:
            self._perguntas_aceleradas = False
            base.VELOCIDADE = self._velocidade_normal

    def etapa_como_funciona(self):
        """Inicio do diagnostico: abre e fecha a explicacao do botao 'Como funciona'."""
        self.ir("/guardiao/boas-vindas/")
        self.assert_texto("Descubra como seu restaurante")
        botao = self.esperar_xpath("//button[contains(., 'Como funciona')]")
        self.clicar(botao, pausa=1.0)
        self.assertTrue(self.esperar("#comoFunciona").is_displayed())
        self.assert_texto("16 perguntas")
        self.passo_lento(2.5)  # tempo para ler a explicacao
        self.clicar(botao, pausa=1.0)
        self.assertFalse(self.esperar("#comoFunciona", visivel=False).is_displayed())

    def test_01_diagnostico_e_plano(self):
        """Diagnostico ESG: perguntas, resultado, plano de acao e missoes (um video so)."""
        self._criar_usuario_e_logar()
        self._rodar([
            ("Como funciona o diagnóstico", self.etapa_como_funciona, True),
            ("Diagnóstico ESG (16 perguntas)", self.etapa_diagnostico_1, True),
            ("Resultado detalhado por pilar", self.etapa_resultado_detalhado, True),
            ("Plano de ação", self.etapa_plano_acao, True),
            ("Missões", self.etapa_missoes, True),
        ])

    def test_02_painel_e_registro_de_gastos(self):
        self._criar_usuario_e_logar()
        self._rodar([
            ("Painel da cozinha", self.etapa_painel_cozinha, True),
            ("Registrar consumo e sugestões", self.etapa_registrar_consumo, True),
        ])

    def test_03_mapa_fornecedores(self):
        self._criar_usuario_e_logar()
        self._rodar([("Mapa de fornecedores e doações", self.etapa_mapa, True)])

    def test_04_passaporte_de_sabores(self):
        self._criar_usuario_e_logar()
        self._rodar([
            ("Cadastro do Passaporte e QR Code", self.etapa_passaporte, True),
            ("Ingredientes do Passaporte", self.etapa_passaporte_ingredientes, True),
            ("Ativar e desativar o Passaporte", self.etapa_passaporte_status, True),
            ("Sair da conta", self.etapa_logout, False),
            ("Cliente acessa o Passaporte sem login", self.etapa_passaporte_publico_anonimo, False),
        ])
