"""Diagnóstico isolado do microfone (não usa o Claude nem a interface).

Uso:
    python -m vox.diagnostico_mic                 # lista dispositivos e testa as entradas padrão
    python -m vox.diagnostico_mic --todos         # testa todas as entradas de todos os drivers
    python -m vox.diagnostico_mic --dispositivo 7 # testa só um dispositivo (índice da lista)
    python -m vox.diagnostico_mic --transcrever   # também passa o melhor resultado no Whisper

Para cada entrada, grava alguns segundos enquanto você fala e mostra, por canal:
volume médio e de pico (dBFS), amostras saturadas e quanto do tempo o detector de
voz (o mesmo do Vox) reconheceu fala. Os .wav ficam em dados/diagnostico/ para ouvir.

Por que testar vários drivers: no Windows o mesmo microfone aparece em MME,
DirectSound, WASAPI e WDM-KS. O Teams e o navegador abrem o dispositivo do
jeito deles e ainda aplicam ganho automático; o Gravador de Som e o Vox não.
Microfones de matriz (array) às vezes entregam 2 ou 4 canais e a voz só em parte
deles, ou um nível tão baixo que só o ganho automático do Teams compensa.
"""

from __future__ import annotations

import argparse
import sys
import time
import wave
from pathlib import Path

import numpy as np

TAXA_VOX = 16000


def reamostrar(audio: np.ndarray, taxa_origem: int, taxa_destino: int = TAXA_VOX) -> np.ndarray:
    """Reamostragem simples (média por bloco + interpolação), suficiente para voz."""
    if taxa_origem == taxa_destino or audio.size == 0:
        return audio.astype(np.float32)
    fator = taxa_origem / taxa_destino
    if fator > 1:   # filtro passa-baixa grosseiro: média móvel do tamanho do fator
        n = max(1, int(round(fator)))
        audio = np.convolve(audio, np.ones(n) / n, mode="same")
    x_novo = np.arange(0, len(audio) / fator) * fator
    return np.interp(x_novo, np.arange(len(audio)), audio).astype(np.float32)


def medir(canal: np.ndarray) -> dict[str, float]:
    """canal em float32 na escala [-1, 1]."""
    if canal.size == 0:
        return {"rms_db": -120.0, "pico_db": -120.0, "saturado": 0.0}
    rms = float(np.sqrt(np.mean(canal.astype(np.float64) ** 2)))
    pico = float(np.max(np.abs(canal)))
    return {"rms_db": 20 * np.log10(max(rms, 1e-6)), "pico_db": 20 * np.log10(max(pico, 1e-6)),
            "saturado": float(np.mean(np.abs(canal) >= 0.98))}


def fracao_de_fala(mono16k: np.ndarray, agressividade: int = 2) -> float:
    import webrtcvad

    vad = webrtcvad.Vad(agressividade)
    pcm = (np.clip(mono16k, -1, 1) * 32767).astype(np.int16)
    n = TAXA_VOX * 30 // 1000
    quadros = [pcm[i:i + n] for i in range(0, len(pcm) - n + 1, n)]
    if not quadros:
        return 0.0
    return sum(vad.is_speech(q.tobytes(), TAXA_VOX) for q in quadros) / len(quadros)


def gravar_wav(caminho: Path, audio: np.ndarray, taxa: int) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(caminho), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(pcm.tobytes())


def listar() -> list[dict]:
    import sounddevice as sd

    apis = sd.query_hostapis()
    padrao_entrada = sd.default.device[0]
    entradas = []
    print("\nDispositivos de entrada:")
    print(f"{'#':>3}  {'driver':<22} {'canais':>6} {'taxa':>7}  nome")
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] < 1:
            continue
        api = apis[d["hostapi"]]["name"]
        marca = " ← padrão" if i == padrao_entrada else (" ← padrão do driver" if apis[d["hostapi"]].get("default_input_device") == i else "")
        print(f"{i:>3}  {api:<22} {d['max_input_channels']:>6} {int(d['default_samplerate']):>7}  {d['name']}{marca}")
        entradas.append({"indice": i, "nome": d["name"], "api": api, "canais": d["max_input_channels"],
                         "taxa": int(d["default_samplerate"]), "padrao": i == padrao_entrada})
    return entradas


def testar(dev: dict, segundos: float, pasta: Path, modo_vox: bool = False) -> dict | None:
    """Grava `segundos` do dispositivo. modo_vox=True abre como o Vox abre hoje (16 kHz, 1 canal)."""
    import sounddevice as sd

    taxa = TAXA_VOX if modo_vox else dev["taxa"]
    canais = 1 if modo_vox else min(dev["canais"], 4)
    rotulo = f"#{dev['indice']} {dev['api']} " + ("[como o Vox: 16 kHz mono]" if modo_vox else f"[{taxa} Hz, {canais} canal(is)]")
    try:
        sd.check_input_settings(device=dev["indice"], samplerate=taxa, channels=canais, dtype="float32")
    except Exception as erro:
        print(f"  {rotulo}: não abre nessa configuração ({str(erro).splitlines()[0]})")
        return {"rotulo": rotulo, "erro": str(erro).splitlines()[0], **dev, "modo_vox": modo_vox}
    print(f"  {rotulo}: fale agora por {segundos:.0f} s (ex.: conte de um a dez)…", flush=True)
    try:
        gravacao = sd.rec(int(segundos * taxa), samplerate=taxa, channels=canais, dtype="float32",
                          device=dev["indice"], blocking=True)
    except Exception as erro:
        print(f"    falhou: {erro}")
        return {"rotulo": rotulo, "erro": str(erro), **dev, "modo_vox": modo_vox}
    gravacao = gravacao[int(0.2 * taxa):]   # descarta o clique de abertura
    por_canal = [medir(gravacao[:, c]) for c in range(canais)]
    melhor = int(np.argmax([m["rms_db"] for m in por_canal]))
    mono16 = reamostrar(gravacao[:, melhor], taxa)
    fala = fracao_de_fala(mono16)
    nome = f"{dev['indice']:02d}-{dev['api'].split()[-1].lower()}-{'vox' if modo_vox else 'nativo'}.wav"
    gravar_wav(pasta / nome, mono16, TAXA_VOX)
    for c, m in enumerate(por_canal):
        destaque = " ← melhor" if c == melhor and canais > 1 else ""
        print(f"    canal {c + 1}: média {m['rms_db']:6.1f} dBFS · pico {m['pico_db']:6.1f} dBFS · "
              f"saturado {m['saturado']:.1%}{destaque}")
    print(f"    voz reconhecida em {fala:.0%} do tempo · arquivo: {pasta / nome}")
    return {"rotulo": rotulo, **dev, "modo_vox": modo_vox, "canal": melhor + 1, "fala": fala,
            "audio": mono16, **por_canal[melhor]}


def veredito(r: dict) -> str:
    if r.get("erro"):
        return "não abre"
    if r["saturado"] > 0.01:
        return "saturado: baixe o ganho"
    if r["pico_db"] < -40:
        return "quase mudo: entrada errada, mudo ou bloqueado pela privacidade"
    if r["rms_db"] < -50 or r["fala"] < 0.1:
        return "baixo demais: aumente o ganho/reforço do microfone"
    if r["rms_db"] < -40:
        return "baixo, mas usável com ganho no Vox"
    return "bom"


def main() -> None:
    p = argparse.ArgumentParser(prog="vox.diagnostico_mic", description=__doc__.splitlines()[0])
    p.add_argument("--dispositivo", type=int, help="índice de um dispositivo da lista")
    p.add_argument("--todos", action="store_true", help="testar todas as entradas de todos os drivers")
    p.add_argument("--segundos", type=float, default=4.0)
    p.add_argument("--pasta", default="dados/diagnostico")
    p.add_argument("--transcrever", action="store_true", help="transcrever o melhor resultado com o Whisper")
    args = p.parse_args()

    try:
        import sounddevice as sd
    except Exception as erro:   # PortAudio ausente etc.
        print(f"[vox] sounddevice não carregou: {erro}")
        sys.exit(1)
    print(f"[vox] PortAudio: {sd.get_portaudio_version()[1]}")
    entradas = listar()
    if not entradas:
        print("\n[vox] Nenhuma entrada de áudio encontrada. Verifique se o microfone está ligado e habilitado "
              "em Configurações › Sistema › Som.")
        sys.exit(1)

    if args.dispositivo is not None:
        alvo = [e for e in entradas if e["indice"] == args.dispositivo]
        if not alvo:
            print(f"[vox] O dispositivo {args.dispositivo} não é uma entrada.")
            sys.exit(1)
    elif args.todos:
        alvo = entradas
    else:   # entrada padrão de cada driver, para comparar o mesmo microfone por caminhos diferentes
        alvo = [e for e in entradas if e["padrao"]]
        apis = sd.query_hostapis()
        for api in apis:
            i = api.get("default_input_device", -1)
            if i >= 0 and not any(e["indice"] == i for e in alvo):
                alvo += [e for e in entradas if e["indice"] == i]

    pasta = Path(args.pasta)
    print(f"\nVou gravar {len(alvo) + 1} vez(es), {args.segundos:.0f} s cada. Fale normalmente, na distância de uso.\n")
    time.sleep(1)
    resultados = []
    padrao = next((e for e in entradas if e["padrao"]), alvo[0])
    resultados.append(testar(padrao, args.segundos, pasta, modo_vox=True))   # exatamente o que o Vox faz hoje
    for dev in alvo:
        resultados.append(testar(dev, args.segundos, pasta))
        time.sleep(0.5)

    print("\nResumo:")
    validos = [r for r in resultados if r]
    for r in validos:
        print(f"  {r['rotulo']}: {veredito(r)}")
    bons = [r for r in validos if not r.get("erro")]
    if not bons:
        print("\n[vox] Nenhuma gravação funcionou. Veja Configurações › Privacidade e segurança › Microfone: "
              "'Permitir que aplicativos da área de trabalho acessem o microfone' precisa estar ligado.")
        return
    melhor = max(bons, key=lambda r: (r["fala"] > 0.1, r["rms_db"]))
    vox = validos[0]
    print(f"\nMelhor resultado: {melhor['rotulo']} (canal {melhor['canal']}).")
    if vox.get("erro") or veredito(vox) != "bom":
        ganho = max(0.0, min(30.0, -26 - melhor["rms_db"]))
        print("Para o Vox usar esse caminho, ajuste o config.toml:")
        print("  [microfone]")
        print(f'  dispositivo = {melhor["indice"]}   # ou um trecho do nome: "{melhor["nome"][:28]}"')
        if melhor["canais"] > 1:
            print(f"  canal = {melhor['canal']}")
        if ganho >= 3:
            print(f"  ganho_db = {ganho:.0f}")
    else:
        print("O jeito como o Vox abre o microfone hoje já funciona; o problema não está na captura.")

    if args.transcrever:
        from .config import SttCfg
        from .ouvido import Transcritor

        t = Transcritor(SttCfg(dispositivo="cpu"))
        audio = melhor["audio"] * (10 ** (max(0.0, -26 - melhor["rms_db"]) / 20))
        texto = t.transcrever((np.clip(audio, -1, 1) * 32767).astype(np.int16))
        print(f"\nWhisper ouviu: {texto or '(nada)'}")


if __name__ == "__main__":
    main()
