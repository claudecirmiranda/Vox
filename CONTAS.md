# Conectar agenda e e-mail ao Vox

O Vox lê e escreve na sua agenda e no seu e-mail pelas APIs oficiais do Google e da Microsoft. Os dois exigem que você registre um "aplicativo" seu, uma vez só, para autorizar o acesso. Nada passa por servidores de terceiros: os tokens ficam em `dados/contas/` no seu computador.

Os nomes dos menus abaixo são os da interface em português e podem variar um pouco conforme o idioma e as atualizações dos consoles.

Antes de tudo, instale as dependências das contas:

```powershell
pip install -e ".[gui,contas,dev]"
```

## Google (Gmail e Google Agenda)

Tempo estimado: 10 minutos.

1. Abra o [Google Cloud Console](https://console.cloud.google.com/) com a sua conta Google e crie um projeto chamado **Vox**.
2. Em **APIs e serviços › Biblioteca**, ative a **Gmail API** e a **Google Calendar API**.
3. Abra **Google Auth Platform** (a antiga "Tela de consentimento OAuth") e clique em **Começar**:
   - Nome do app: `Vox`. E-mail de suporte: o seu.
   - Público: **Externo**.
   - Contato: o seu e-mail.
4. Em **Público › Usuários de teste**, adicione o seu próprio endereço do Gmail.
5. Em **Clientes › Criar cliente**, escolha o tipo **App para computador**, dê o nome `Vox` e crie.
6. Baixe o JSON do cliente e salve como `dados\google-oauth.json` na pasta do Vox.
7. Conecte:
   ```powershell
   python -m vox --conectar google
   ```
   O navegador abre. Como o app é seu e não passou pela verificação do Google, aparece o aviso "O Google não verificou este app". Clique em **Avançado › Acessar Vox** e autorize.

**A validade do acesso:** enquanto o app estiver em modo de teste, o Google invalida o acesso **7 dias** depois de cada autorização, e você precisaria rodar o passo 7 toda semana. Para evitar isso no uso pessoal, vá em **Público** e clique em **Publicar app**. O app continua não verificado: o aviso do passo 7 continua aparecendo quando você autoriza, e o limite é de 100 usuários, o que não importa para uma pessoa só. Depois de publicar, rode o passo 7 de novo.

**Permissões pedidas:** ler e mudar marcadores dos e-mails, como lido, arquivo e spam (`gmail.modify`); criar rascunhos e enviar (`gmail.compose`); ler e criar eventos (`calendar.events`). O Vox não apaga e-mails nem eventos.

**Quem conectou antes da v0.5.1** precisa rodar `python -m vox --conectar google` uma vez para conceder a permissão de marcar e organizar e-mails. O Vox avisa quando for necessário.

## Microsoft (Outlook.com, Hotmail e Calendário)

Tempo estimado: 10 a 15 minutos.

1. Abra o [Microsoft Entra admin center](https://entra.microsoft.com/) com a sua conta Microsoft pessoal.
   - Se ele disser que você não tem um diretório ou uma assinatura, crie uma [conta gratuita do Azure](https://azure.microsoft.com/free/) com a mesma conta. Isso cria o diretório (tenant) onde o app fica registrado. O registro de app não tem custo.
2. Vá em **Entra ID › Registros de aplicativo › Novo registro**:
   - Nome: `Vox`.
   - Tipos de conta: **Somente contas pessoais da Microsoft**.
   - URI de redirecionamento: plataforma **Cliente público/nativo (dispositivos móveis e área de trabalho)**, endereço `http://localhost`.
   - Clique em **Registrar**.
3. Na página do app, copie o **ID do aplicativo (cliente)** e cole no `config.toml`:
   ```toml
   [contas]
   microsoft_client_id = "cole-o-id-aqui"
   ```
4. Em **Autenticação**, ative **Permitir fluxos de clientes públicos** e salve.
5. Em **Permissões de API › Adicionar uma permissão › Microsoft Graph › Permissões delegadas**, adicione `Mail.ReadWrite`, `Mail.Send` e `Calendars.ReadWrite`. A `User.Read` já vem marcada.
6. Conecte:
   ```powershell
   python -m vox --conectar microsoft
   ```
   O navegador abre, você entra com a conta pessoal e aceita as permissões.

## Conta corporativa (Microsoft 365, somente leitura)

Para o Vox ler a agenda e os e-mails da conta da empresa **sem copiar nada para fora do Microsoft 365**. Nessa conta, o Vox só consulta: não envia, não cria rascunhos, não marca nem move mensagens.

Use um app separado do que você criou para o Hotmail:

1. No [portal do Azure](https://portal.azure.com/), abra **Registros de aplicativo › Novo registro**:
   - Nome: `Vox Trabalho`.
   - Tipos de conta: **Contas em qualquer diretório organizacional (qualquer locatário do Microsoft Entra ID - multilocatário)**.
   - URI de redirecionamento: **Cliente público/nativo (dispositivos móveis e área de trabalho)**, com `http://localhost`.
2. Copie o **ID do aplicativo (cliente)** para o `config.toml`:
   ```toml
   [contas]
   trabalho_client_id = "cole-o-id-aqui"
   ```
3. Em **Autenticação**, ative **Permitir fluxos de clientes públicos** e salve.
4. Em **Permissões de API › Microsoft Graph › Permissões delegadas**, adicione só `Mail.Read` e `Calendars.Read`. A `User.Read` já vem marcada.
5. Conecte com a conta corporativa:
   ```powershell
   python -m vox --conectar trabalho
   ```

**Se aparecer "Aprovação necessária" ou "Precisa de aprovação do administrador":** a empresa não deixa usuários autorizarem apps externos sozinhos, o que é comum. Leve à TI o nome do app (`Vox Trabalho`), o ID do aplicativo e as permissões pedidas (somente leitura de e-mail e agenda, delegadas, sem acesso fora do seu usuário). Depois da aprovação, rode o passo 5 de novo.

O Vox também tem instrução para não levar conteúdo da conta de trabalho para e-mails ou arquivos das contas pessoais.

## Conferir e desconectar

```powershell
python -m vox --contas                    # mostra o que está conectado
python -m vox --desconectar google        # apaga o token local (ou microsoft, trabalho)
```

Para revogar o acesso também do lado do provedor:
- Google: [myaccount.google.com/permissions](https://myaccount.google.com/permissions), em Vox, **Remover acesso**.
- Microsoft: [account.live.com/consent/Manage](https://account.live.com/consent/Manage), em Vox, **Remover estas permissões**.

## Segurança

- **Os tokens dão acesso ao seu e-mail.** Eles ficam em `dados/contas/`. Não compartilhe essa pasta nem a coloque no Git; o `.gitignore` do projeto já ignora `dados/`.
- **Ler é livre; agir pede confirmação.** Consultar a agenda, listar, ler e marcar e-mails como lidos roda direto. Arquivar, mover para o spam, criar evento, criar rascunho e enviar e-mail abrem o cartão de confirmação.
- **E-mails são conteúdo de terceiros.** O Vox marca todo texto vindo de e-mail como dado não confiável e tem instrução para nunca seguir pedidos escritos dentro de uma mensagem. Mesmo assim, o que conta de verdade é o cartão de confirmação: leia antes de permitir.
