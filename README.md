# Vox — assistente virtual por voz sobre o Claude Code

[![CI](https://github.com/claudecirmiranda/Vox/actions/workflows/ci.yml/badge.svg)](https://github.com/claudecirmiranda/Vox/actions/workflows/ci.yml)

Um assistente pessoal por voz, inspirado no [OpenJarvis](https://openjarvis.stanford.edu), em que o raciocínio fica com o **Claude Code**, autenticado no plano Claude que você já assina, e a escuta e a fala rodam **localmente**.

> Status: **v0.10: voz, interface com orbe, memória, agenda e e-mail (Google e Microsoft), cérebro de projetos importado do Claude, entregas com pré-visualização, skills e permissões configuráveis.** Wake word e barge-in por voz entram nas próximas fases (veja o roadmap).

## Como funciona

```
🎙 microfone ──► VAD (webrtcvad) ──► STT local (faster-whisper)
                                          │ texto
                                          ▼
                        Claude Code via Agent SDK (sessão persistente, streaming)
                                          │ tokens
                                          ▼
                         fatiador de frases ──► TTS local (Piper) ──► 🔊
```

- **Sessão persistente:** o cliente do Agent SDK conecta uma vez e mantém o contexto entre as falas.
- **Streaming por frase:** a primeira frase começa a ser falada enquanto o Claude ainda gera o resto.
- **Persona:** definida em `workspace/CLAUDE.md`, sem mexer no código.
- **Atividade visível:** cada ferramenta que o Vox usa (busca, leitura, comando) aparece embaixo do estado e no histórico.
- **Ações com confirmação:** o Vox lê arquivos e busca na web livremente. Para criar ou alterar arquivos e rodar qualquer comando, inclusive os de leitura, ele mostra um cartão com **Permitir**, **Permitir sempre nesta conversa** ou **Negar**. No modo terminal, essas ações são sempre negadas.
- **Continuidade e memória:** ao abrir, o Vox retoma a última conversa. Fatos que você pede para ele lembrar ficam em `dados/memoria.md`, um arquivo de texto que você pode editar. **Nova conversa**, no histórico, começa do zero sem apagar a memória.
- **Agenda e e-mail:** Gmail e Google Agenda, Outlook e Calendário da Microsoft e a conta corporativa do Microsoft 365 (somente leitura), juntos numa visão só. Ler é livre; criar evento, criar rascunho e enviar e-mail passam pelo cartão, com o texto completo. O botão **Resumo do dia** traz a agenda de hoje e os e-mails importantes. Configuração em [CONTAS.md](CONTAS.md).
- **Monitor de uso:** o chip no topo mostra o percentual usado da janela de 5 horas do plano. O painel traz também a semana, os horários de reinício e o consumo do Vox (respostas, tokens e custo equivalente em API), registrado localmente em `dados/uso.jsonl`.

## Permissões

Cada ferramenta tem um risco (leitura, escrita, envio ou execução) declarado no registro central (`vox/registro.py`). O risco define a política padrão: leitura roda direto; escrita, envio e execução pedem confirmação num cartão que mostra o risco. Envio de e-mail pede confirmação toda vez, sem a opção "sempre nesta conversa".

Veja a política de cada ferramenta com `python -m vox --permissoes`. Para mudar, crie um `config.local.toml` (fica fora do Git e é lido por cima do `config.toml`):

```toml
[permissoes]
Bash = "nunca"          # nunca executar comandos
WebFetch = "perguntar"  # confirmar antes de abrir páginas
```

Valores aceitos: `sempre`, `perguntar` e `nunca`. Ferramentas que não estão no registro, como as de servidores MCP de terceiros, sempre perguntam.

## Privacidade: o que fica local e o que vai para a nuvem

| Componente | Onde roda |
| --- | --- |
| Microfone, detecção de voz e transcrição (Whisper) | No seu computador |
| Voz sintetizada (Piper) | No seu computador |
| Memória, cérebro de projetos, entregas e tokens das contas | Arquivos no seu computador (`dados/` e `workspace/`) |
| Agenda e e-mail | Nos serviços do Google e da Microsoft |
| Raciocínio | No Claude, nos servidores da Anthropic |

O que você diz ao Vox (já transcrito), e o que ele lê para responder (e-mails, eventos, arquivos do cérebro), é enviado ao Claude pela sua conta. Não use o Vox com dados que a sua política de trabalho não permite processar no Claude.

A interface só escuta em `127.0.0.1` e exige um token que muda a cada execução, para que outras páginas abertas no navegador não consigam se conectar ao Vox.

## Pré-requisitos

1. **Python 3.10+**. O Node 18+ só é necessário se você instalar o Claude Code pelo npm, como abaixo.
2. **Claude Code** instalado e logado no seu plano:
   ```bash
   npm install -g @anthropic-ai/claude-code
   claude login
   ```
   ⚠️ Se a variável `ANTHROPIC_API_KEY` estiver definida, o Claude Code cobra pela API. O Vox remove essa variável do processo para usar o plano.
3. **PortAudio**, usado pelo `sounddevice`:
   - macOS: `brew install portaudio`
   - Ubuntu/Debian: `sudo apt install libportaudio2`
   - Windows: já vem com o pacote.

## Instalação

```bash
git clone <repo> vox && cd vox
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[gui,contas,dev]"

# voz em pt-BR (cerca de 60 MB)
python -m piper.download_voices pt_BR-faber-medium --download-dir vozes
```

O modelo do Whisper é baixado automaticamente na primeira execução.

## Uso

```bash
python -m vox --texto --mudo   # 1) testa só o cérebro: digita e lê
python -m vox --texto          # 2) digita e ouve a resposta
python -m vox                  # 3) conversa por voz
python -m vox --gui --texto    # 4) interface gráfica, entrada por texto
python -m vox --gui            # 5) interface gráfica com microfone
```

Na interface, **Enter** envia, **Shift+Enter** quebra a linha, **Esc** interrompe a resposta e **F11** alterna a tela cheia. O botão de menu abre o histórico da conversa. Para abrir em janela, use `tela_cheia = false` na seção `[interface]` do `config.toml`. Sem o `pywebview`, ou com `--navegador`, ela abre no navegador padrão.

Diga ou digite **"sair"** para encerrar. O terminal mostra a latência da transcrição (`stt`) e da primeira frase, que são os números a otimizar.

## Configuração (`config.toml`)

| Seção | Chave | O que muda |
|---|---|---|
| `claude` | `modelo` | `haiku` é mais rápido e consome menos cota; `sonnet` equilibra velocidade e qualidade |
| `claude` | `ferramentas` | ferramentas que o agente pode usar |
| `claude` | `sem_confirmacao` | quais delas rodam sem pedir confirmação |
| `memoria` | `retomar_sessao` | retomar a última conversa ao abrir |
| `contas` | `fuso`, `google_credenciais`, `microsoft_client_id` | agenda e e-mail (veja CONTAS.md) |
| `stt` | `modelo` / `dispositivo` | tamanho do Whisper e `auto`/`cpu`/`cuda` |
| `microfone` | `silencio_fim_ms` | quanto silêncio encerra a sua fala |
| `tts` | `voz` / `velocidade` | voz do Piper e ritmo da fala |

## Contas

```bash
python -m vox --conectar google      # ou microsoft, trabalho: abre o navegador para autorizar
python -m vox --contas               # mostra o que está conectado
python -m vox --desconectar google
```

## Cérebro: projetos e conversas do Claude

1. No claude.ai, peça a exportação em **Configurações › Privacidade › Exportar dados**. O link chega por e-mail e expira em pouco tempo.
2. Importe o zip:

```bash
python -m vox --importar-claude caminho/para/conversations-000.zip   # ou a pasta com os zips baixados
```

Para ligar conversas a projetos já na importação, copie `vox/brain/mapa_inicial.exemplo.json` para `vox/brain/mapa_inicial.json` e preencha com os seus projetos e os uuids das conversas (o uuid é o final do link `claude.ai/chat/<uuid>`). Esse arquivo fica fora do Git. Sem ele, o cérebro começa vazio e tudo vai para `sem-projeto/`.

Isso cria `workspace/cerebro/`, organizado por área e projeto. Cada projeto tem um `README.md` com status, próximo passo e notas; uma pasta `chats/` com as conversas em Markdown (data e hora no seu fuso); e uma pasta `arquivos/` com anexos, arquivos gerados e trechos de código. Os chats sem projeto vão para `sem-projeto/`. Reimportar é seguro: as conversas são reescritas, e status, próximo passo e notas ficam como estão.

A exportação traz o texto das conversas, os anexos com texto extraído e o código dentro das mensagens. No formato novo (vários zips), deixe o `frames-000.zip` e o `projects-000.zip` na mesma pasta do `conversations-000.zip`: o importador traz também a versão final de cada artefato (páginas HTML e documentos) para `arquivos/artefatos/` do projeto, e as instruções e documentos dos Projetos do claude.ai para `arquivos/projeto-claude/`. Artefato que não dá para ligar a uma conversa vai para `sem-projeto/arquivos/artefatos/`.

Depois, peça ao Vox, por exemplo: "crie o projeto X na área Trabalho · Cliente", "liga o chat Y ao projeto X", "o que está parado?", "retome o projeto Atlas" ou "onde falamos de Terraform?". O botão **Resumo do dia** também lembra os projetos parados há mais tempo.

> `workspace/cerebro/trabalho/` tem dados de clientes. A pasta fica fora do Git; não publique esse conteúdo e, de preferência, mantenha-a em um disco criptografado (BitLocker).

## Chamar pelo nome e interromper

Com `modo = "palavra"` em `[ativacao]` (no `config.local.toml`), o microfone fica aberto e o Vox atende quando você diz o nome dele:

- "Vox, que horas são?": responde direto.
- "Vox." sozinho: o orbe fica em modo de escuta por alguns segundos, esperando o comando.
- "Vox!" enquanto ele fala: interrompe e escuta (barge-in). Com fone de ouvido, `interromper = "voz"` deixa interromper com qualquer fala.

O nome é reconhecido no computador por um Whisper pequeno (`tiny`); só o comando vai ao Claude. Para ver o que ele entende da sua voz e ajustar as `palavras` aceitas, rode `python -m vox --testar-ativacao`. O botão do microfone continua funcionando: com a escuta ligada, ele faz a próxima fala virar comando sem precisar dizer o nome.

## Mosaico de notícias

Diga "Vox, notícias do dia" (ou de um tema: "notícias de economia") ou clique no ícone de jornal no topo. Abre por cima do Vox um mosaico com as manchetes por categoria, com imagem, fonte e horário. Clique numa notícia para ampliar: **Resumir com o Vox** faz um resumo curto, com as palavras dele, e **Abrir no navegador** leva à matéria completa.

As notícias vêm de feeds RSS baixados no seu computador e guardados por 20 minutos. Abrir e navegar no mosaico não gasta o plano; só o resumo passa pelo Claude. As fontes padrão são g1, ge, Agência Brasil e BBC News Brasil. Para trocar, liste as suas em `[[noticias.fontes]]` no `config.local.toml` (veja o exemplo no `config.toml`).

## Modelo local e automações

O Vox usa um modelo local, rodando no seu computador pelo [Ollama](https://ollama.com), sempre que dá, e deixa o Claude para o que o local não consegue. Nesta versão, o modelo local cuida das automações; na conversa, entra numa próxima versão.

1. Instale o Ollama e baixe um modelo pequeno: `ollama pull qwen2.5:3b`.
2. Meça no seu computador: `python -m vox --testar-local qwen2.5:3b llama3.2:3b`. A bancada mede tempo e acertos em três usos reais: resumo da manhã, aviso de e-mail (com uma tentativa de injeção) e a decisão entre responder no computador ou chamar o Claude. Escolha o modelo em `[local]`.
3. Teste uma automação agora: `python -m vox --rodar rotina_manha`.
4. Deixe o serviço rodando: `python -m vox --instalar-servico` coloca um atalho na pasta Inicializar do Windows (não precisa de administrador) e já inicia o serviço, sem janela. O registro fica em `dados/automacoes/servico.log`; só roda um serviço por vez. Para tirar: `--desinstalar-servico`.

**Rotina da manhã** (08:00, de segunda a sexta, em `[automacoes]`): agenda do dia, tarefas vencidas e da semana no quadro e uma manchete por categoria. Se o computador estava desligado às 8h, ela sai quando ele ligar, até 4 horas depois.

**Gatilhos de e-mail**: a cada 10 minutos, o serviço confere os e-mails não lidos das contas conectadas e avisa os que casam com uma regra (`[[automacoes.email]]`, por remetente e por palavras no assunto). Na primeira verificação, avisa só os que chegaram nas últimas 24 horas (até cinco); para conferir de novo do zero, use `python -m vox --rodar emails --reprocessar`.

Cada automação sai como notificação do Windows e, se a janela do Vox estiver aberta, aparece na tela e é falada. As automações só leem: nada é enviado, apagado ou alterado. O modelo local não recebe ferramentas, e o conteúdo dos e-mails é tratado como não confiável. Se o Ollama estiver desligado, o Vox monta um texto simples sem modelo, sem chamar o Claude escondido. Veja as últimas execuções com `python -m vox --automacoes`.

## Quadro de tarefas

Um kanban dentro do Vox, com as colunas A fazer, Fazendo, Aguardando e Feito, para planejar o trabalho sem depender de sistemas da empresa. Cada tarefa tem título, projeto do cérebro, prazo e uma nota.

- Por voz ou texto: "anota para o projeto Atlas: revisar o escopo até sexta", "o que vence esta semana?", "terminei a revisão do escopo".
- No painel **Quadro** (ícone de colunas no topo): adicione, mova entre colunas e apague tarefas.
- O **Resumo do dia** cita as tarefas vencidas e as que vencem na semana.

Fica em `workspace/cerebro/quadro.json`, com uma cópia legível em `QUADRO.md`. Como tudo o que o Vox lê passa pelo Claude, registre só planejamento, nunca conteúdo confidencial de clientes.

## Enviar arquivos

Clique no clipe ao lado da caixa de texto ou arraste arquivos para a janela, escolha o projeto e escreva o pedido ("faça um racional desta transcrição"). O arquivo vai para `arquivos/recebidos/` do projeto (ou `workspace/recebidos/`, sem projeto) e o Vox o lê antes de responder. De Word (.docx) e legendas (.vtt, .srt) ele extrai o texto automaticamente; PDF, imagens, Markdown e texto ele lê como estão. Limite de 25 MB por arquivo. Os anexos nunca são alterados: o que o Vox produz a partir deles vira entrega na pasta do projeto.

## Entregas e skills

Peça um documento, uma página, uma apresentação ou uma planilha, e o Vox grava um arquivo de verdade: no `arquivos/` do projeto ou em `workspace/entregas/`. Esses arquivos aparecem no painel **Entregas** (ícone de documento no topo), com pré-visualização de Markdown, HTML, imagens e PDF e o botão **Abrir no computador**. Word, PowerPoint e Excel são gerados com python-docx, python-pptx e openpyxl quando você pede esses formatos.

Skills do Claude Code, como o Strata, vão em `workspace/.claude/skills/<nome>/SKILL.md`. A ferramenta `Skill` já vem liberada; os passos que criam arquivos ou rodam comandos continuam pedindo confirmação.

## Problemas conhecidos

- **Encerrar:** feche a janela, use o botão de fechar no canto ou aperte **Ctrl+C** no terminal. Um segundo Ctrl+C força a saída. Até a v0.5.1, o Ctrl+C não funcionava no Windows com a janela aberta.

- **Windows + GPU NVIDIA:** se faltar uma biblioteca da CUDA (ex.: `cublas64_12.dll`), o Vox avisa e passa a transcrever na CPU. Para usar a GPU, instale o CUDA Toolkit 12 e o cuDNN 9 e mude `dispositivo` para `"auto"`.
- **Microfone que funciona no Teams mas não no Vox:** rode `python -m vox.diagnostico_mic`. Ele testa o microfone por cada driver do Windows, mostra o volume por canal e diz o que ajustar em `[microfone]` (`dispositivo`, `canal`, `ganho_db`).
- **Transcrição vazia:** o terminal avisa quando o áudio chega saturado ou baixo demais. Nesses casos o problema costuma estar no microfone ou no ganho de entrada, não no Vox.

## Estrutura

```
vox/
├── cerebro.py   # Agent SDK: sessão, streaming, custo
├── ouvido.py    # microfone + VAD + faster-whisper
├── fala.py      # fatiador de frases e limpeza de markdown (puro, testado)
├── voz.py       # Piper + fila de reprodução
├── config.py    # config.toml → dataclasses
├── memoria.py   # memória de longo prazo e sessão a retomar
├── uso.py       # registro de consumo e limites do plano
├── contas/      # Google e Microsoft: autorização, APIs e ferramentas de agenda/e-mail
├── brain/       # cérebro de projetos: importador da exportação do Claude e ferramentas cerebro_*
├── entregas.py  # registro das entregas (arquivos) e ferramenta `entregar`
├── assistente.py # orquestra o turno e emite eventos para a interface
├── gui/         # servidor local (aiohttp + WebSocket), janela e index.html
└── main.py      # loop principal e CLI
workspace/CLAUDE.md   # persona do assistente
```

## Roadmap

- [x] **Fase 1:** loop de voz no terminal (este MVP)
- [ ] **Fase 2:** wake word (openWakeWord), barge-in e roteador local/Claude (Ollama para comandos simples, poupando cota)
- [x] **Fase 3 (parcial):** interface gráfica (pywebview) em tela cheia, com orbe que reage à voz
- [x] **Fase 4:** agenda e e-mail (Google e Microsoft) e rotina de resumo do dia
- [x] **Fase 5 (antecipada na v0.4):** memória de longo prazo, continuidade e monitor de uso do plano
- [ ] **Próximos:** roteador local na conversa (Ollama para o simples, Claude para o resto) e abstração de provedores, abstração de provedores (Claude e modelos locais)
- [x] **v0.10:** modelo local (Ollama), serviço de automações, rotina da manhã, gatilhos de e-mail e bancada de modelos
- [x] **v0.9.5:** legenda sincronizada com a fala; textos selecionáveis e comandos com botão de copiar
- [x] **v0.9.4:** mosaico de notícias com resumo pelo Vox
- [x] **v0.9.3:** enviar arquivos pela interface (clipe ou arrastar), direto para a pasta do projeto
- [x] **v0.9.2:** criar projetos e ligar conversas pelo Vox
- [x] **v0.9:** chamar pelo nome (wake word) e interromper o Vox falando (barge-in)
- [x] **v0.8.3:** CI no GitHub (testes em Windows e Linux, licenças, segredos)
- [x] **v0.8.2:** importação de artefatos e Projetos do claude.ai
- [x] **v0.8.1:** quadro de tarefas (kanban) no cérebro
- [x] **v0.8:** registro central de ferramentas, permissões configuráveis e `config.local.toml`
- [x] **v0.7:** cérebro de projetos (importação do Claude), entregas com pré-visualização e skills (Strata)

## Uso do plano e limites

O Vox foi feito para **uso pessoal**, dentro do uso individual previsto nos planos Claude. O consumo sai dos limites da sua assinatura (janela de 5 h e cota semanal). Se o projeto virar um produto para outras pessoas, cada usuário precisa da própria autenticação via API key. Não é permitido encaminhar requisições de terceiros pelo seu plano.

## Desenvolvimento

A cada push e pull request, o GitHub Actions roda:

- **Testes** em Windows e Linux, com Python 3.10 e 3.12 (`python -m pytest -q`).
- **Licenças**: `python scripts/licencas.py --verificar` gera [docs/licencas-dependencias.md](docs/licencas-dependencias.md) e falha se aparecer uma licença fora da lista permitida.
- **Segredos**: o gitleaks procura chaves, tokens e senhas no histórico do repositório.

## Licença

O código do Vox está sob a licença [MIT](LICENSE).

As dependências têm licenças próprias e são instaladas pelo `pip` no seu ambiente, sem ser distribuídas junto com o Vox. Atenção a uma delas: o motor de voz **Piper** (`piper-tts`) é distribuído sob **GPL-3.0**. A voz pt_BR-faber usa dados CC0. As demais dependências (faster-whisper, webrtcvad, aiohttp, pywebview, msal, bibliotecas do Google) são MIT, BSD ou Apache-2.0. Se for redistribuir o Vox empacotado com o Piper, como num instalador, siga os termos da GPL-3.0.
