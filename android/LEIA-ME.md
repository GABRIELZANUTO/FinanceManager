# Aplicativo Android (Google Play)

Este projeto Android roda o mesmo código Django do site dentro do celular: o Chaquopy embute o Python, o
`expensemanager/localserver.py` serve as telas em `127.0.0.1` e o `MainActivity.java` mostra essas telas numa WebView.
Os dados ficam na área privada do app (`files/dados/`), e tudo funciona sem internet.

> **Versão atual: só no celular** (`CLOUD_SYNC` desligado, o padrão). Onde este texto fala de conta online, vale:
> sem criação de conta, sem exclusão de conta a declarar, e em "Segurança dos dados" o app **não coleta nem compartilha dados**.

## O que precisa estar instalado

- JDK 17 ou mais novo
- Android SDK com a plataforma 36 (Android Studio instala; ou defina `ANDROID_HOME`)
- Python 3.12 no PATH (o build usa para instalar o Django dentro do app e para rodar `scripts/montar_android.py`).
  Se o comando não for `python`, ajuste `BUILD_PYTHON` em `gradle.properties` (por exemplo `python3.12`).

O Gradle e o resto vêm sozinhos pelo `gradlew`.

## Antes da primeira publicação

1. **Identificador do app.** Em `gradle.properties`, confira `APP_ID` (hoje `br.app.financaspessoais`). Depois do
   primeiro envio ao Google Play ele **nunca mais pode mudar**.
2. **Endereço do site.** Copie `expensemanager/local_settings.example.py` para `expensemanager/local_settings.py` e
   preencha `SYNC_SERVER_URL` com o endereço https do site. Sem isso o app funciona, mas quem tocar em "Entrar na minha
   conta online" precisa digitar o endereço em Avançado.
3. **Site no ar com a política de privacidade.** O Google Play pede dois endereços públicos, servidos pelo próprio site:
   - Política de privacidade: `https://SEU-SITE/privacidade/`
   - Exclusão de conta: `https://SEU-SITE/privacidade/#excluir-conta`

   Para a política mostrar um e-mail de contato, defina `PRIVACY_CONTACT` no ambiente do site.
4. **Chave de envio.** O build de release assina com a chave em `upload-keystore.jks`, descrita em `keystore.properties`
   (os dois ficam fora do git). **Guarde uma cópia dos dois arquivos num lugar seguro.** Se perder, dá para pedir ao
   Google uma chave nova (Play Console, Integridade do app), mas leva alguns dias. Para criar outra do zero:

   ```bash
   keytool -genkeypair -keystore upload-keystore.jks -storetype PKCS12 -alias upload -keyalg RSA -keysize 4096 -validity 10000
   ```

   e escreva `keystore.properties`:

   ```properties
   storeFile=upload-keystore.jks
   storePassword=...
   keyAlias=upload
   keyPassword=...
   ```

## Gerar o pacote para o Google Play

```bash
cd android
./gradlew bundleRelease          # Windows: gradlew.bat bundleRelease
```

O arquivo sai em `app/build/outputs/bundle/release/app-release.aab`. O build copia antes o código Python do sistema
(`scripts/montar_android.py`), então o app sempre leva a mesma versão do site.

**A cada nova versão,** aumente `APP_VERSION_CODE` (1, 2, 3...) e ajuste `APP_VERSION_NAME` em `gradle.properties`. O
Google Play recusa um pacote com um número de versão que já foi enviado.

Para testar num celular ou emulador: `./gradlew installDebug` instala a versão de teste (ícone igual, identificador com
`.debug`, pode ficar instalada junto com a da loja).

## Checklist do Play Console

**Criar o app:** nome "Finanças Pessoais", idioma padrão Português (Brasil), aplicativo, gratuito.

**Contas pessoais novas:** o Google exige um **teste fechado com pelo menos 12 testadores por 14 dias seguidos** antes
de liberar a produção. Envie o `.aab` primeiro para "Teste fechado" e convide os testadores pelo e-mail.

**Conteúdo do app** (menu Política e programas):

| Item | Resposta |
|---|---|
| Política de privacidade | `https://SEU-SITE/privacidade/` |
| Acesso ao app | Todas as funções estão disponíveis sem login (a conta online é opcional). |
| Anúncios | Não contém anúncios. |
| Classificação do conteúdo | Categoria "Utilitário, produtividade, comunicação ou outro"; responda "não" a todas as perguntas. |
| Público-alvo | 18 anos ou mais (a política diz que o app não é para crianças). |
| Recursos financeiros | Declare que o app é de controle de finanças pessoais (orçamento e registro de gastos) e que **não** oferece serviços financeiros: não empresta, não movimenta dinheiro, não é banco, corretora nem carteira digital. |
| App governamental, saúde, notícias | Não. |
| Exclusão de conta | O app permite criar conta: sim. Endereço: `https://SEU-SITE/privacidade/#excluir-conta`. Dentro do app: Sincronização, Excluir conta online. |

**Segurança dos dados:**

- Coleta dados? **Sim**, mas só quando a pessoa conecta uma conta online (opcional). Sem conta, nada sai do celular.
- Todos os dados são criptografados em trânsito: **sim** (só HTTPS; o app recusa HTTP para fora do aparelho).
- A pessoa pode pedir a exclusão: **sim** (no app e no site).
- Compartilhamento com terceiros: **nenhum**.
- Tipos coletados, todos **opcionais**, para **funcionalidade do app** e **gerenciamento da conta**, nenhum usado para
  publicidade:
  - Informações pessoais: **Nome**, **Endereço de e-mail**, **IDs do usuário** (o nome de usuário)
  - Informações financeiras: **Outras informações financeiras** (as transações, contas e orçamentos que a pessoa registra)

**Página da loja:** os textos estão em `docs/play-store/listagem.md` e as imagens em `docs/play-store/`:

| Arquivo | Uso no Play Console |
|---|---|
| `icone.png` (512 x 512) | Ícone do app |
| `destaque.png` (1024 x 500) | Gráfico de recursos |
| `celular-1-painel.png` a `celular-4-graficos.png` (1080 x 2160) | Capturas de tela do telefone |

## Como o app funciona por dentro

- `app/src/main/java/app/financas/MainActivity.java`: inicia o Python, mostra as telas, salva os arquivos exportados
  (CSV, backup) onde a pessoa escolher, abre o seletor de arquivos para importar, imprime os relatórios (`window.AndroidApp`),
  abre links externos fora do app, trata o botão Voltar (fecha a janela aberta, volta a página, sai) e pede uma
  sincronização quando a internet volta ou o app volta para a frente.
- `res/xml/network_security_config.xml`: HTTP só para `127.0.0.1`; para fora, só HTTPS.
- `res/xml/data_extraction_rules.xml` e `backup_rules.xml`: o backup do Android leva `files/dados/` (banco e
  sincronização), menos a chave secreta, que é criada de novo no aparelho novo.
- Só celulares de 64 bits (`arm64-v8a`) e o emulador `x86_64`: o Python 3.12 do Chaquopy não tem versão de 32 bits.
