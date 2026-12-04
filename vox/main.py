"""Loop principal: ouvir → transcrever → perguntar ao Claude → falar.

Uso:
    python -m vox              # modo voz (microfone + alto-falante)
    python -m vox --texto      # digita no teclado, ouve a resposta falada
    python -m vox --texto --mudo   # só texto (bom para testar o cérebro)
    python -m vox --gui            # interface gráfica (some --texto para desligar o microfone)
"""

from __future__ import annotations

import argparse
from pathlib import Path
import asyncio
import os
import sys
import time

from . import config as cfgmod
from .cerebro import Cerebro
from .fala import FatiadorDeFrases

SAIR = {"sair", "tchau", "encerrar", "desligar"}


async def responder(cerebro: Cerebro, voz, pergunta: str) -> None:
    fatiador = FatiadorDeFrases()
    t0 = time.perf_counter()
    primeira = True
    print(f"\n{cerebro.cfg.nome}: ", end="", flush=True)
    async for pedaco in cerebro.perguntar(pergunta):
        print(pedaco, end="", flush=True)
        for frase in fatiador.alimentar(pedaco):
            if primeira:
                primeira = False
                print(f"  [1ª frase em {time.perf_counter() - t0:.1f}s]", end="", flush=True)
            if voz:
                voz.falar(frase)
    for frase in fatiador.finalizar():
        if voz:
            voz.falar(frase)
    print()
    if voz:
        await asyncio.to_thread(voz.aguardar)


async def principal(args: argparse.Namespace) -> None:
    cfg = cfgmod.carregar(args.config)

    voz = None
    if not args.mudo:
        from .voz import Voz

        voz = Voz(cfg.tts, cfg.caminho(cfg.tts.voz))

    mic = transcritor = None
    if not args.texto:
        from .ouvido import Microfone, Transcritor, diagnosticar_audio

        transcritor = Transcritor(cfg.stt)
        mic = Microfone(cfg.mic)

    cerebro = Cerebro(cfg)
    print("[vox] Conectando ao Claude Code…")
    await cerebro.iniciar()
    print(f"[vox] {cfg.nome} pronto. Diga ou digite 'sair' para encerrar.\n")

    try:
        while True:
            if args.texto:
                pergunta = (await asyncio.to_thread(input, "Você: ")).strip()
            else:
                print("🎙  ouvindo…", flush=True)
                audio = await asyncio.to_thread(mic.ouvir)
                aviso = diagnosticar_audio(audio)
                if aviso:
                    print(f"[vox] ⚠ {aviso}")
                t0 = time.perf_counter()
                pergunta = await asyncio.to_thread(transcritor.transcrever, audio)
                print(f"Você: {pergunta}  [stt {time.perf_counter() - t0:.1f}s]")
            if not pergunta:
                continue
            if pergunta.lower().strip(" .!?") in SAIR:
                if voz:
                    voz.falar("Até mais!")
                    await asyncio.to_thread(voz.aguardar)
                break
            await responder(cerebro, voz, pergunta)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        await cerebro.encerrar()


def gerenciar_contas(cfg, args) -> None:
    from .contas import Contas, ErroConta

    contas = Contas(cfg)
    if args.conectar:
        conta = contas.todas[args.conectar]
        print(f"[vox] Abrindo o navegador para autorizar a conta {conta.rotulo}…")
        try:
            endereco = conta.autorizar()
        except ErroConta as erro:
            print(f"[vox] {erro}")
            sys.exit(1)
        print(f"[vox] Conta {conta.rotulo} conectada: {endereco or '(endereço não informado)'}")
    if args.desconectar:
        contas.todas[args.desconectar].armazem.apagar()
        print(f"[vox] Conta {args.desconectar} desconectada (token local apagado).")
    for st in contas.status():
        estado = f"conectada ({st['endereco']})" if st["conectada"] else "não conectada"
        if st["conectada"] and st.get("somente_leitura"):
            estado += ", somente leitura"
        print(f"  {st['rotulo']}: {estado}")


def testar_ativacao(cfg) -> None:
    """Escuta e mostra o que o Whisper pequeno ouve em cada fala, e se o Vox atenderia."""
    import threading

    from .config import SttCfg
    from .escuta import remover_palavra, tem_palavra
    from .ouvido import Microfone, Transcritor

    a = cfg.ativacao
    rapido = Transcritor(SttCfg(modelo=a.modelo, idioma=cfg.stt.idioma, dispositivo=cfg.stt.dispositivo))
    print(f"[vox] Fale frases com e sem \"{cfg.nome}\" (Ctrl+C para sair). Palavras aceitas: {', '.join(a.palavras)}\n")
    parar = threading.Event()
    try:
        for audio in Microfone(cfg.mic).segmentos(parar):
            texto = rapido.transcrever(audio, dica=f"{cfg.nome}.", so_fala=True)
            if tem_palavra(texto, a.palavras):
                resto = remover_palavra(texto, a.palavras)
                print(f"  ATENDERIA  \"{texto}\"" + (f"  -> comando: \"{resto}\"" if resto else "  -> esperaria o comando"))
            else:
                print(f"  ignoraria  \"{texto}\"")
    except KeyboardInterrupt:
        parar.set()
    print("\nSe o nome não for reconhecido, acrescente em [ativacao] palavras a forma que aparece acima.")


def mostrar_permissoes(cfg) -> None:
    from . import memoria, entregas  # noqa: F401  (registram suas ferramentas)
    from .brain import ferramentas as _cerebro  # noqa: F401
    from .contas import ferramentas as _contas  # noqa: F401
    from .registro import REGISTRO, ROTULO_RISCO, Politica

    politica = Politica.do_config(cfg.permissoes, cfg.claude.sem_confirmacao)
    nativas = [n for n in REGISTRO if not n.startswith("mcp__")]
    nomes = [n for n in nativas if n in cfg.claude.ferramentas] + [n for n in REGISTRO if n.startswith("mcp__")]
    print(f"{'ferramenta':<24} {'risco':<10} política")
    for nome, risco, decisao in politica.tabela(nomes):
        marca = "  (config)" if nome in politica.sobrescritas else ""
        print(f"{nome.split('__')[-1]:<24} {ROTULO_RISCO[risco]:<10} {decisao}{marca}")
    for aviso in politica.avisos:
        print(f"[vox] Atenção: {aviso}")
    print("\nMude em [permissoes] no config.local.toml. Ferramentas de fora do registro sempre perguntam.")


def importar_claude(cfg, exportacao: str) -> None:
    from .brain import Cerebro as CerebroDeProjetos
    from .brain.importador import importar

    pasta = cfg.caminho(cfg.cerebro.pasta)
    cerebro = CerebroDeProjetos.abrir(pasta, usar_mapa=True)
    novo = not cerebro.existe
    print(f"[vox] Importando {exportacao} para {pasta}…")
    try:
        rel = importar(cerebro, Path(exportacao), fuso=cfg.contas.fuso)
    except (FileNotFoundError, ValueError, KeyError) as erro:
        print(f"[vox] Não foi possível importar: {erro}")
        sys.exit(1)
    print(f"[vox] {rel.resumo()}")
    if novo:
        print("[vox] Cérebro criado com o mapa inicial de projetos. Abra cerebro/INDICE.md para conferir.")
    if rel.sem_projeto:
        print(f"[vox] Sem projeto ({len(rel.sem_projeto)}): " + "; ".join(rel.sem_projeto[:10])
              + ("…" if len(rel.sem_projeto) > 10 else ""))
        print("[vox] Peça ao Vox para classificá-los, ou mova-os para um projeto em projetos.json.")
    print("[vox] Atenção: trabalho/ tem dados de clientes. A pasta fica fora do Git; não a publique.")


def run() -> None:
    p = argparse.ArgumentParser(prog="vox", description="Assistente por voz sobre o Claude Code")
    p.add_argument("--texto", action="store_true", help="entrada pelo teclado em vez do microfone")
    p.add_argument("--mudo", action="store_true", help="não falar as respostas")
    p.add_argument("--config", default="config.toml")
    p.add_argument("--gui", action="store_true", help="abrir a interface gráfica")
    p.add_argument("--conectar", choices=["google", "microsoft", "trabalho"], help="autorizar uma conta de agenda e e-mail")
    p.add_argument("--desconectar", choices=["google", "microsoft", "trabalho"], help="remover a autorização de uma conta")
    p.add_argument("--contas", action="store_true", help="mostrar as contas conectadas")
    p.add_argument("--permissoes", action="store_true", help="mostrar a política de cada ferramenta")
    p.add_argument("--servico", action="store_true", help="rodar o serviço de automações (sem janela)")
    p.add_argument("--instalar-servico", action="store_true", help="iniciar o serviço sozinho no login do Windows")
    p.add_argument("--desinstalar-servico", action="store_true", help="remover o início automático do serviço")
    p.add_argument("--rodar", metavar="AUTOMACAO", help="rodar uma automação agora: rotina_manha ou emails")
    p.add_argument("--reprocessar", action="store_true", help="com --rodar emails: esquecer os e-mails já vistos")
    p.add_argument("--automacoes", action="store_true", help="mostrar as últimas execuções das automações")
    p.add_argument("--testar-local", nargs="*", metavar="MODELO", help="medir o modelo local (Ollama)")
    p.add_argument("--testar-ativacao", action="store_true", help="testar o reconhecimento do nome (wake word)")
    p.add_argument("--importar-claude", metavar="EXPORT", help="importar a exportação do Claude (conversations-000.zip, a pasta dos zips ou o zip antigo)")
    p.add_argument("--navegador", action="store_true", help="com --gui: usar o navegador em vez da janela")
    args = p.parse_args()
    if args.importar_claude:
        importar_claude(cfgmod.carregar(args.config), args.importar_claude)
        return
    if args.servico or args.instalar_servico or args.desinstalar_servico or args.rodar or args.automacoes:
        from .automacoes import Registro
        from .automacoes import servico as srv

        cfg = cfgmod.carregar(args.config)
        if args.instalar_servico or args.desinstalar_servico:
            srv.instalar(cfg, remover=args.desinstalar_servico)
        elif args.rodar:
            asyncio.run(srv.rodar_uma(cfg, args.rodar, args.reprocessar))
        elif args.automacoes:
            itens = Registro(cfg.caminho(cfg.memoria.pasta_dados) / "automacoes").recentes(15)
            for i in itens:
                print(f"{i['quando'][:16].replace('T', ' ')}  {i['titulo']}  [{i['motor']}]\n    {i['texto'][:200]}")
            if not itens:
                print("[vox] Nenhuma automação rodou ainda. Teste com: python -m vox --rodar rotina_manha")
        else:
            try:
                asyncio.run(srv.servico(cfg))
            except KeyboardInterrupt:
                pass
        return
    if args.testar_local is not None:
        from .bancada import rodar

        rodar(cfgmod.carregar(args.config), args.testar_local)
        return
    if args.testar_ativacao:
        testar_ativacao(cfgmod.carregar(args.config))
        return
    if args.permissoes:
        mostrar_permissoes(cfgmod.carregar(args.config))
        return
    if args.conectar or args.desconectar or args.contas:
        gerenciar_contas(cfgmod.carregar(args.config), args)
        return
    if args.gui:
        from .gui.janela import abrir

        abrir(cfgmod.carregar(args.config), usar_voz=not args.mudo, usar_mic=not args.texto,
              navegador=args.navegador)
        return
    # No terminal, o input() roda numa thread que o Ctrl+C não interrompe no Windows:
    # o handler encerra o processo direto (o CLI do Claude fecha junto ao perder a entrada).
    from .sair import ao_pedir_saida

    ao_pedir_saida(lambda: os._exit(0))
    try:
        asyncio.run(principal(args))
    except KeyboardInterrupt:
        pass
    os._exit(0)


if __name__ == "__main__":
    run()
