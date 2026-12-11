"""Conta demonstrativa com dados fictícios, só para apresentar o sistema.

`preparar_conta_demo()` é idempotente: recria os dados da conta demo a cada
chamada, sem tocar nas contas de usuários reais.
"""

import random
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from empresas.models import EmpresaESG, Parceiro
from gastos.models import (
    Apoio,
    DicaMeta,
    Gasto,
    MetaConsumo,
    MetaEquipe,
    Registro,
    Sugestao,
    Treinamento,
)
from guardiao.esg.analise import (
    analisar,
    calcular_nota_geral,
    gerar_plano_de_acao,
)
from guardiao.esg.missoes import missoes
from guardiao.esg.perguntas import perguntas
from guardiao.models import Diagnostico, Ingrediente, MissaoPlano, Passaporte

DEMO_EMAIL = "demo@projetoimpacta.demo"
DEMO_NOME = "Restaurante Sabor do Recife (Demo)"
DEMO_SLUG = "sabor-do-recife-demo"


def _respostas(pontos_por_id):
    return [
        {"id": p["id"], "pilar": p["pilar"], "pontos": pontos_por_id.get(p["id"], 2)}
        for p in perguntas
    ]


def _criar_diagnostico(usuario, pontos_por_id, dias_atras, concluidas=()):
    respostas = _respostas(pontos_por_id)
    pilares = analisar(respostas)
    diag = Diagnostico.objects.create(
        usuario=usuario,
        nota_geral=round(calcular_nota_geral(respostas), 1),
        pilares={k: round(v, 1) for k, v in pilares.items()},
        respostas=respostas,
    )
    # auto_now_add: ajusta a data depois de criar
    Diagnostico.objects.filter(pk=diag.pk).update(
        criado_em=timezone.now() - timedelta(days=dias_atras)
    )
    plano = gerar_plano_de_acao(respostas, missoes)
    MissaoPlano.objects.bulk_create([
        MissaoPlano(
            diagnostico=diag,
            missao_id=m["id"],
            pilar=m["pilar"],
            semana=m["semana"],
            concluida=m["id"] in concluidas,
        )
        for m in plano
    ])


DIAS_DE_HISTORICO = 30


def _criar_registros(usuario, hoje):
    """Consumo dos 30 dias até ontem.

    O dia de hoje fica sempre livre, para quem estiver testando a demo
    registrar algo e ver o painel mudar.
    """
    rnd = random.Random(42)
    registros = []
    for d in range(1, DIAS_DE_HISTORICO + 1):
        dia = hoje - timedelta(days=d)
        fim_de_semana = dia.weekday() >= 4
        fator = 1.25 if fim_de_semana else 1.0
        melhora = 1 + d * 0.004  # dias mais recentes consomem um pouco menos
        registros += [
            Registro(usuario=usuario, tipo="agua", data=dia, quantidade=round(rnd.uniform(780, 1000) * fator * melhora)),
            Registro(usuario=usuario, tipo="energia", data=dia, quantidade=round(rnd.uniform(62, 82) * fator * melhora, 1)),
            Registro(usuario=usuario, tipo="desperdicio", data=dia, quantidade=round(rnd.uniform(2.4, 5.2) * fator * melhora, 1), observacao="Sobras do buffet" if fim_de_semana else ""),
        ]
        if d % 3 == 0:
            registros.append(Registro(usuario=usuario, tipo="doacao", data=dia, quantidade=round(rnd.uniform(3, 9), 1), observacao="Doado ao Banco de Alimentos"))
    Registro.objects.bulk_create(registros)


@transaction.atomic
def atualizar_registros_demo(usuario):
    """Mantém o histórico da demo andando junto com o calendário.

    Os dados da demo só são criados quando alguém clica em "Ver conta Demo".
    Quem continua logado e volta outro dia veria o histórico parado no
    passado. Se o dia virou (sobrou registro mais antigo que 30 dias) ou o
    histórico sumiu, refaz os 30 dias até ontem. O que alguém registrou hoje
    fica; o resto da demo (diagnósticos, metas, passaporte) não é tocado.
    """
    if usuario.username != DEMO_EMAIL:
        return False
    hoje = timezone.localdate()
    primeiro_dia = hoje - timedelta(days=DIAS_DE_HISTORICO)
    regs = Registro.objects.filter(usuario=usuario)
    dia_virou = regs.filter(data__lt=primeiro_dia).exists()
    sem_historico = not regs.filter(data=primeiro_dia).exists()
    if not dia_virou and not sem_historico:
        return False
    Registro.objects.filter(usuario=usuario, data__lt=hoje).delete()
    _criar_registros(usuario, hoje)
    return True


def _dados_globais(hoje):
    """Tabelas sem dono: só preenche se estiverem vazias."""
    if not MetaConsumo.objects.exists():
        MetaConsumo.objects.bulk_create([
            MetaConsumo(tipo="agua", valor_diario=900),
            MetaConsumo(tipo="energia", valor_diario=75),
            MetaConsumo(tipo="desperdicio", valor_diario=4),
        ])

    if not Treinamento.objects.exists():
        Treinamento.objects.bulk_create([
            Treinamento(titulo="Como pesar e registrar o desperdício", minutos=5, ordem=1),
            Treinamento(titulo="Armazenamento correto de alimentos (PVPS)", minutos=8, ordem=2),
            Treinamento(titulo="Uso consciente de água na cozinha", minutos=6, ordem=3),
            Treinamento(titulo="Aproveitamento integral de alimentos", minutos=10, ordem=4),
        ])

    if not Gasto.objects.exists():
        rnd = random.Random(7)
        gastos = []
        for mes in range(3):
            base = hoje.replace(day=1) - timedelta(days=30 * mes)
            gastos += [
                Gasto(categoria="insumos", descricao="Hortifruti e proteínas", valor=Decimal(rnd.randint(7800, 9400)), data=base + timedelta(days=4)),
                Gasto(categoria="folha", descricao="Equipe de cozinha e salão", valor=Decimal("12500.00"), data=base + timedelta(days=5)),
                Gasto(categoria="aluguel", descricao="Aluguel do ponto", valor=Decimal("4200.00"), data=base + timedelta(days=9)),
                Gasto(categoria="energia", descricao="Conta de luz", valor=Decimal(rnd.randint(1250, 1700)), data=base + timedelta(days=12)),
                Gasto(categoria="agua", descricao="Conta de água", valor=Decimal(rnd.randint(380, 520)), data=base + timedelta(days=13)),
                Gasto(categoria="gas", descricao="Botijões de gás", valor=Decimal(rnd.randint(540, 700)), data=base + timedelta(days=15)),
                Gasto(categoria="manutencao", descricao="Manutenção da câmara fria", valor=Decimal(rnd.randint(200, 450)), data=base + timedelta(days=18)),
                Gasto(categoria="marketing", descricao="Impulsionamento de posts", valor=Decimal("350.00"), data=base + timedelta(days=20)),
            ]
        Gasto.objects.bulk_create(gastos)

    if not EmpresaESG.objects.exists():
        EmpresaESG.objects.bulk_create([
            EmpresaESG(nome="Padaria Raízes do Nordeste", cnpj="00.000.000/0001-01", cidade="Recife", estado="PE", latitude=Decimal("-8.047562"), longitude=Decimal("-34.877000"), setor="Padaria", evidencias_esg="Compostagem de resíduos e compra direta de agricultores familiares."),
            EmpresaESG(nome="Cozinha Solidária Maré", cnpj="00.000.000/0001-02", cidade="Olinda", estado="PE", latitude=Decimal("-8.008890"), longitude=Decimal("-34.855280"), setor="Restaurante", evidencias_esg="Doa excedentes diariamente e emprega moradores da comunidade."),
        ])

    if not Parceiro.objects.exists():
        Parceiro.objects.bulk_create([
            Parceiro(nome="Sítio Verde Vida", tipo="produtor", cidade="Vitória de Santo Antão", estado="PE", latitude=Decimal("-8.118000"), longitude=Decimal("-35.291000"), produtos="hortaliças, ovos, macaxeira", contato="(81) 90000-0001", praticas_esg="Produção orgânica e irrigação por gotejamento."),
            Parceiro(nome="Cooperativa Mãos que Plantam", tipo="produtor", cidade="Gravatá", estado="PE", latitude=Decimal("-8.201000"), longitude=Decimal("-35.564000"), produtos="frutas, laticínios", contato="(81) 90000-0002", praticas_esg="Cooperativa de agricultura familiar."),
            Parceiro(nome="Banco de Alimentos do Recife", tipo="entidade", cidade="Recife", estado="PE", latitude=Decimal("-8.057800"), longitude=Decimal("-34.882900"), aceita_doacao=True, contato="(81) 90000-0003", praticas_esg="Redistribui alimentos para instituições locais."),
        ])


@transaction.atomic
def preparar_conta_demo():
    """Cria (ou recria) a conta demonstrativa e devolve o usuário."""
    User = get_user_model()
    hoje = timezone.localdate()

    usuario, criado = User.objects.get_or_create(
        username=DEMO_EMAIL,
        defaults={"email": DEMO_EMAIL, "first_name": DEMO_NOME},
    )
    if criado or usuario.has_usable_password():
        # Ninguém consegue entrar com senha: só pelo botão de demonstração.
        usuario.set_unusable_password()
        usuario.first_name = DEMO_NOME
        usuario.email = DEMO_EMAIL
        usuario.is_staff = False
        usuario.is_superuser = False
        usuario.save()

    # Limpa dados antigos da demo para recriar do zero
    Registro.objects.filter(usuario=usuario).delete()
    Sugestao.objects.filter(autor=usuario).delete()
    MetaEquipe.objects.filter(autor=usuario).delete()
    Diagnostico.objects.filter(usuario=usuario).delete()
    Passaporte.objects.filter(proprietario=usuario).delete()

    _dados_globais(hoje)
    _criar_registros(usuario, hoje)

    # Sugestões da equipe com apoios
    sugestoes = [
        "Trocar as lâmpadas da cozinha por LED",
        "Reaproveitar talos e cascas em caldos e farofas",
        "Instalar arejadores nas torneiras da pia",
    ]
    for i, texto in enumerate(sugestoes):
        s = Sugestao.objects.create(texto=texto, autor=usuario)
        if i == 0:
            Apoio.objects.create(sugestao=s, usuario=usuario)

    # Metas da equipe
    meta1 = MetaEquipe.objects.create(titulo="Reduzir o desperdício em 20% até o fim do mês", prazo=hoje + timedelta(days=21), autor=usuario)
    meta2 = MetaEquipe.objects.create(titulo="Doar excedentes toda semana", prazo=hoje + timedelta(days=45), autor=usuario)
    DicaMeta.objects.create(meta=meta1, texto="Pesar as sobras no fim de cada turno ajuda a achar o padrão.", autor=usuario)
    DicaMeta.objects.create(meta=meta1, texto="Ajustar as porções do buffet nos dias de menor movimento.", autor=usuario)
    DicaMeta.objects.create(meta=meta2, texto="Combinar horário fixo de retirada com o Banco de Alimentos.", autor=usuario)

    # Diagnósticos ESG: um antigo (fraco) e um recente (melhor)
    _criar_diagnostico(
        usuario,
        {"agua": 1, "desperdicio": 0, "energia": 1, "residuos": 1, "oleo": 0, "embalagens": 2,
         "fornecedores_locais": 1, "regras_equipe": 2, "entregadores": 1, "reuniao_equipe": 1, "canal_clientes": 2,
         "financeiro": 1, "metas": 0, "formalizacao": 2, "estoque": 1, "acompanhamento": 0},
        dias_atras=60,
    )
    _criar_diagnostico(
        usuario,
        {"agua": 3, "desperdicio": 2, "energia": 2, "residuos": 1, "oleo": 1, "embalagens": 2,
         "fornecedores_locais": 3, "regras_equipe": 3, "entregadores": 2, "reuniao_equipe": 2, "canal_clientes": 3,
         "financeiro": 3, "metas": 1, "formalizacao": 3, "estoque": 2, "acompanhamento": 1},
        dias_atras=3,
        concluidas=("residuos",),
    )

    # Passaporte de Sabores público
    passaporte = Passaporte.objects.create(
        nome_restaurante=DEMO_NOME,
        proprietario=usuario,
        slug=DEMO_SLUG,
        historia="Nascemos em 2015 na zona norte do Recife, com receitas de família e o compromisso de valorizar o que é produzido perto de nós.",
        impacto_comunitario="Doamos em média 6 kg de alimentos por semana e contratamos moradores do bairro.",
        programa_fidelidade="A cada 10 refeições, a próxima sobremesa é por conta da casa.",
    )
    Ingrediente.objects.bulk_create([
        Ingrediente(passaporte=passaporte, nome="Macaxeira", origem="Vitória de Santo Antão - PE", fornecedor="Sítio Verde Vida", descricao="Colhida na semana, sem agrotóxicos."),
        Ingrediente(passaporte=passaporte, nome="Queijo coalho", origem="Gravatá - PE", fornecedor="Cooperativa Mãos que Plantam", descricao="Produção artesanal de agricultura familiar."),
        Ingrediente(passaporte=passaporte, nome="Camarão", origem="Itamaracá - PE", fornecedor="Associação de Pescadores", descricao="Pesca artesanal e sustentável."),
    ])

    return usuario
