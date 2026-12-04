from vox.fala import FatiadorDeFrases, limpar_para_fala


def alimentar_tudo(texto: str, passo: int = 3) -> list[str]:
    f = FatiadorDeFrases()
    saida = []
    for i in range(0, len(texto), passo):  # simula o streaming token a token
        saida += f.alimentar(texto[i : i + passo])
    return saida + f.finalizar()


def test_divide_frases_no_streaming():
    texto = "Bom dia! Hoje vai fazer sol em Belo Horizonte. Quer saber a previsão da semana?"
    assert alimentar_tudo(texto) == [
        "Bom dia! Hoje vai fazer sol em Belo Horizonte.",
        "Quer saber a previsão da semana?",
    ]


def test_frase_curta_junta_com_a_proxima():
    assert alimentar_tudo("Ok. Vou verificar isso agora mesmo.") == ["Ok. Vou verificar isso agora mesmo."]


def test_abreviacao_nao_corta_frase():
    out = alimentar_tudo("Marquei com o Dr. Paulo amanhã às dez horas. Algo mais?")
    assert out[0] == "Marquei com o Dr. Paulo amanhã às dez horas."


def test_emite_antes_do_fim():
    f = FatiadorDeFrases()
    assert f.alimentar("A primeira frase terminou aqui. E a segunda ainda") == ["A primeira frase terminou aqui."]
    assert f.finalizar() == ["E a segunda ainda"]


def test_limpa_markdown():
    bruto = "## Resumo\n- **Item um** com `código`\n- veja [o site](https://x.com) e https://y.com"
    assert limpar_para_fala(bruto) == "Resumo Item um com código veja o site e"


def test_remove_bloco_de_codigo():
    assert limpar_para_fala("Exemplo: ```python\nprint(1)\n``` pronto.") == "Exemplo: pronto."


def test_codigo_fica_so_na_tela():
    from vox.fala import FatiadorDeFrases, limpar_para_fala

    assert limpar_para_fala("Edite o `config.toml` agora.") == "Edite o config.toml agora."
    assert limpar_para_fala("Rode `pip install -e .` e pronto.") == "Rode e pronto."
    f = FatiadorDeFrases()
    frases = f.alimentar("Deixei o comando na tela. ```bash\ncd pasta.\n\ngit push. \n``` Depois me avise se deu certo. ")
    frases += f.finalizar()
    assert frases == ["Deixei o comando na tela.", "Depois me avise se deu certo."]
