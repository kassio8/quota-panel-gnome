# Quota Panel para GNOME

![Ícone do Quota Panel](quota-panel-color.svg)

O Quota Panel mostra na barra superior a porcentagem usada da janela de cinco horas da assinatura Codex. O menu apresenta as janelas informadas pelo Codex e seus horários de renovação. O número exibido não representa um total diário de tokens.

Projeto independente criado por [kassio8](https://github.com/kassio8), sem vínculo, patrocínio ou aprovação da OpenAI ou do GNOME. O nome Codex identifica o CLI com que a extensão funciona.

## Compatibilidade

O GNOME 46 foi validado em sessão real. A primeira Release estável proposta, `1.0.0`, destina-se somente a essa versão do GNOME.

Os alvos de desenvolvimento são GNOME 42–44 (legado) e 45–51 (moderno). Os demais alvos têm cobertura nos testes automatizados aplicáveis e ainda aguardam validação individual em sessão real. Veja os resultados em [DISTRIBUTION.md](DISTRIBUTION.md).

## Requisitos e dependências

### Usar a extensão instalada por ZIP

- Uma sessão GNOME em versão alvo e o GJS fornecido pelo GNOME Shell.
- Codex CLI instalado e autenticado na conta do próprio usuário.
- GTK4 e libadwaita para abrir as configurações e a interface de atualização. Eles acompanham normalmente o GNOME.
- Python 3.9 ou superior para usar o atualizador manual, que usa apenas a biblioteca padrão para validar Releases e ZIPs. Python não é necessário para o indicador consultar cotas.

A extensão não inclui nem instala Codex CLI, Python, Node.js ou credenciais. Ela chama `codex app-server` localmente e não envia prompts. O leitor limita a resposta a 1 MiB e a consulta a 15 segundos; o Shell interrompe o processo após 20 segundos.

### Instalar pelo código-fonte

Para obter a fonte e executar `install.sh`, use Git, Python 3, `glib-compile-schemas` e GNOME Shell. No Ubuntu, os pacotes são:

```bash
sudo apt update
sudo apt install git python3 libglib2.0-bin
```

O instalador não instala dependências do sistema automaticamente. Os nomes podem variar em outras distribuições; consulte a documentação do gerenciador de pacotes local.

### Abrir o instalador gráfico por fonte

O script `install-gui.sh` usa Zenity para apresentar o resultado da instalação. No Ubuntu:

```bash
sudo apt install zenity
```

Zenity não é necessário para carregar a extensão nem consultar cotas. O atalho de atualização usa GJS, GTK4 e libadwaita; não depende do Zenity.

### Codex CLI

Instale o Codex CLI seguindo o [guia oficial de instalação e início de sessão](https://developers.openai.com/codex/cli/). No terminal, confirme que está disponível:

```bash
codex --version
```

Depois, execute `codex` e siga as opções de início de sessão documentadas no guia oficial. A extensão não pede nem lê diretamente tokens.

### Desenvolvimento e testes

Além dos requisitos acima, a validação completa usa GJS, Node.js, Python 3, `glib-compile-schemas`, `desktop-file-validate` e GTK4/libadwaita para o teste da janela. No Ubuntu:

```bash
sudo apt install gjs nodejs libglib2.0-bin desktop-file-utils gir1.2-gtk-4.0 gir1.2-adw-1
```

Esses pacotes são para desenvolvimento/testes e não são dependências de consulta da extensão. Os pacotes GTK/GJS geralmente já estão presentes numa instalação GNOME.

## Instalação pelo ZIP

Quando a Release estável `v1.0.0` estiver publicada, baixe `quota-panel-modern.shell-extension.zip` e `SHA256SUMS` dessa mesma [Release](https://github.com/kassio8/quota-panel-gnome/releases). Ela terá somente o ZIP para GNOME 46. Confira a versão do GNOME, verifique o ZIP e instale a partir da pasta do download:

```bash
gnome-shell --version
sha256sum -c SHA256SUMS && gnome-extensions install --force quota-panel-modern.shell-extension.zip
```

Saia e entre novamente na sessão. Se necessário, ative a extensão:

```bash
gnome-extensions enable codex-quota@kassio8
```

## Instalação pelo repositório

```bash
git clone https://github.com/kassio8/quota-panel-gnome.git
cd quota-panel-gnome
sh install.sh
```

O instalador monta os arquivos para a versão do GNOME detectada, preserva as configurações existentes e tenta ativar a extensão. Caso a sessão atual não carregue o código novo, saia e entre novamente. Para a janela de resultado, execute `sh install-gui.sh` depois de instalar Zenity.

## Como utilizar

O indicador fica na barra superior. O menu mostra as janelas de cota, a última hora de consulta e as ações **Atualizar agora** e **Configurações…**. Para a extensão consultar a conta correta, o Codex CLI deve estar instalado e autenticado para o mesmo usuário da sessão gráfica.

Se o CLI estiver fora dos locais detectados, execute `command -v codex` no terminal e informe o caminho absoluto em **Configurações → Caminho do executável**. Caminhos com espaços são aceitos. Deixe o campo vazio para voltar à detecção automática.

## Configurações

- **Tipo de logo:** colorida, monocromática ou terminal.
- **Tamanho da logo:** 12 a 24 pixels.
- **Intervalo entre consultas:** 30 a 900 segundos.
- **Caminho do executável:** caminho absoluto do Codex CLI ou vazio para detecção automática.

As opções ficam em GSettings e persistem entre sessões. Restaurar o padrão redefine somente tipo e tamanho da logo.

## Como atualizar

As atualizações são manuais e opcionais. A consulta ocorre somente quando você abre o atalho **Atualizar Quota Panel** no menu de aplicativos. Não há verificações periódicas em segundo plano nem instalações sem sua autorização. A janela apresenta as mudanças da Release antes de baixar o pacote e mostra notas acumuladas quando você pulou versões, se o histórico estiver disponível.

Escolha **Agora não** ou feche a janela para encerrar sem alterar a instalação. Recusar não prejudica a consulta de cotas nem o uso da versão atual; você pode abrir o atalho novamente quando quiser.

Quando a versão instalada é conhecida, o atualizador só instala uma Release estável com versão superior. Uma instalação sem versão de distribuição identificada pode migrar para a Release estável compatível.

A extensão cria o atalho ao ativar, remove-o na desativação normal e o recria na próxima ativação. A extensão copia os componentes do atualizador para a área de dados do usuário, portanto o atalho não depende de manter o repositório clonado. O atualizador aceita somente Releases estáveis oficiais, valida pacote, versão, compatibilidade e SHA-256 antes de substituir os arquivos. Ao concluir, saia e entre novamente na sessão quando solicitado.

O atualizador troca os dois diretórios em uma única operação no Linux. Se o sistema de arquivos não oferecer suporte à troca atômica, a atualização é cancelada e a instalação atual é preservada.

A versão anterior fica em `gnome-shell/extensions/codex-quota@kassio8.quota-panel-backup`, dentro do diretório de dados do usuário. Se o processo for interrompido logo após a troca, ou se houver um conflito no destino do backup após a troca, procure a cópia em `gnome-shell/extensions/.quota-panel-recovery-*/previous`. Se a interrupção ocorreu antes da troca, esse diretório pode conter apenas o pacote novo preparado. Confira a versão em `metadata.json` antes de usar uma cópia. A recuperação é manual e pode ser feita sem carregar a extensão.

Se o atualizador informar um conflito de backup ou uma recuperação pendente, confira o caminho mostrado na mensagem. Com a janela do atualizador fechada, mova o item para uma pasta segura fora de `gnome-shell/extensions` antes de tentar novamente. Preserve os arquivos de terceiros e a única cópia da versão anterior. Se não souber o que o item contém, guarde-o inteiro.

O atualizador sincroniza arquivos e diretórios com `fsync`. A durabilidade em queda de energia depende do sistema de arquivos e do armazenamento. Aguarde o fim da atualização antes de desinstalar. O GNOME não usa o bloqueio do atualizador e pode disputar a remoção dos arquivos. Se o diretório já estiver ausente na troca, o atualizador não o recria.

## Como desinstalar

```bash
gnome-extensions uninstall codex-quota@kassio8
```

No fluxo normal, a desativação remove o atalho e preserva as preferências. Se a extensão já estiver desativada, o GNOME não chama uma rotina adicional ao desinstalá-la. Se um encerramento abrupto ou uma falha de limpeza deixar um atalho órfão, a próxima ativação reconcilia o atalho. Se a extensão tiver sido removida e o atalho persistir, remova `org.kassio8.QuotaPanel.Updater.desktop` em `$XDG_DATA_HOME/applications` (ou `~/.local/share/applications`).

## Solução de problemas

- **Indicador ausente:** abra o aplicativo Extensões, confirme que Quota Panel está ativado e entre novamente na sessão.
- **CLI não encontrado:** confirme `codex --version`, autenticação e o caminho configurado.
- **Atualização indisponível:** confira a conexão com a API do GitHub e se há uma Release estável com o pacote para sua versão alvo do GNOME.
- **Atualizador indisponível:** confirme que Python 3 está instalado. O erro não interfere na consulta de cotas.

## Desenvolvimento

Na raiz do projeto:

```bash
python3 validate.py
sh package.sh
```

Os pacotes de desenvolvimento são gerados em `dist/`. Consulte [README-ARQUITETURA.md](README-ARQUITETURA.md) para a estrutura interna e [DISTRIBUTION.md](DISTRIBUTION.md) para empacotamento, validação e publicação. Não distribua ZIPs antes da validação em sessões GNOME reais das versões declaradas.

## Privacidade e licença

A extensão consulta o processo local `codex app-server`, lê a resposta de cotas e não envia prompts ou telemetria própria. O CLI é responsável pela comunicação autenticada. O atualizador acessa manualmente a API e os assets públicos das Releases oficiais do GitHub; não solicita tokens ou credenciais. Não publique tokens, arquivos de autenticação nem respostas pessoais em issues.

Código e ícones próprios sob GPL-2.0-or-later. Veja [LICENSE](LICENSE) e [NOTICE](NOTICE). A licença não concede direitos sobre marcas de terceiros.
