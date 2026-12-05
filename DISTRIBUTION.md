# Distribuição do Quota Panel para GNOME

Projeto independente de kassio8: https://github.com/kassio8/quota-panel-gnome. Esta documentação descreve o estado e o procedimento de publicação. Os intervalos declarados nos pacotes são alvos; somente sessões efetivamente testadas devem ser anunciadas como compatíveis.

## Pacotes e validação atual

- `quota-panel-legacy.shell-extension.zip`: alvo GNOME 42–44, com adaptadores legados.
- `quota-panel-modern.shell-extension.zip`: alvo GNOME 45–51, com módulos ES.

O GNOME 46 foi validado em sessão real. Foram confirmadas a instalação, a desinstalação e a reinstalação, a criação, remoção e recriação do atalho e a preservação das preferências. A interface do atualizador foi aprovada nos temas claro e escuro, com testes gráficos em Wayland e X11.

A suíte aprovou 66 testes automatizados. O fluxo completo de atualização foi validado em ambiente isolado, incluindo backup, integridade SHA-256 e preservação das preferências. A migração por uma Release oficial ainda está pendente. A primeira Release estável proposta, `1.0.0`, destina-se somente ao GNOME 46. Os demais alvos têm cobertura nos testes automatizados aplicáveis e ainda aguardam validação individual em sessão real.

## Dependências de distribuição

No Ubuntu, o uso dos scripts de construção e validação requer Python 3.9 ou superior, GJS, Node.js, `glib-compile-schemas`, `desktop-file-validate` e bibliotecas GTK4/libadwaita:

```bash
sudo apt install python3 gjs nodejs libglib2.0-bin desktop-file-utils gir1.2-gtk-4.0 gir1.2-adw-1
```

O instalador de fonte também usa Git. Zenity é usado somente pela janela de resultado de `install-gui.sh`. O atualizador instalado usa Python 3.9 ou superior para a biblioteca padrão e GJS/GTK4/libadwaita para a interface. O empacotador não inclui dependências de desenvolvimento, Codex CLI, credenciais, caminhos locais ou caches.

## Convenção de versões

Use SemVer `MAJOR.MINOR.PATCH`, com tag `vX.Y.Z`, por exemplo `v1.2.0`. Releases estáveis não podem ser marcadas como pré-lançamento. Tags com sufixo prerelease (como `-rc.1`) são ignoradas pelo atualizador.

A versão semântica de distribuição é diferente do campo `metadata.json` chamado `version`, que o ecossistema GNOME pode usar para a numeração de extensões. O Quota Panel grava a versão em `distribution-version` dentro de `metadata.json`. Não derive a versão semântica da versão numérica do GNOME.

Instalações-fonte e ZIPs candidatos sem `--version` mantêm `distribution-version: null`; o atualizador as identifica como desconhecidas e não inventa uma versão. Não altere a versão da fonte para testar uma atualização.

## Construir e validar uma versão

A partir da raiz do repositório, `sh package.sh` ou `python3 build.py` sem `--version` gera pacotes candidatos com faixas alvo amplas e `distribution-version: null`. Esses arquivos servem para avaliação, não para publicar uma Release estável.

Para a primeira Release estável proposta, gere o pacote para GNOME 46 em um diretório de saída vazio:

```bash
python3 build.py --version 1.0.0 --tested-shell-versions 46 --output dist/release-v1.0.0-gnome46
(cd dist/release-v1.0.0-gnome46 && sha256sum -c SHA256SUMS)
```

O empacotador gera `quota-panel-modern.shell-extension.zip` e `SHA256SUMS`. O `metadata.json` dentro do ZIP deve conter `distribution-version: "1.0.0"` e `shell-version: ["46"]`. Confira também o UUID e a presença dos arquivos do atualizador antes de publicar.

O empacotador gera apenas as famílias presentes na lista e declara somente as versões informadas. Para incluir outras versões, valide cada uma em sessão real. O asset legado, `quota-panel-legacy.shell-extension.zip`, é gerado quando a lista inclui pelo menos um alvo de GNOME 42 a 44.

## Notas de lançamento

O atualizador lê as notas do campo `body` da Release oficial. Escreva notas verdadeiras, específicas e úteis para usuários. O conteúdo é mostrado como texto inerte, com títulos/listas legíveis; HTML, scripts, imagens e links incorporados não são executados nem carregados. O botão para a página original só é exibido para URLs de Releases deste repositório.

Quando a versão instalada é conhecida, o atualizador só instala uma Release estável com versão superior. Uma instalação sem versão de distribuição identificada pode migrar para a Release estável compatível. O backup mantém a versão substituída disponível para recuperação manual em caso de falha ou interrupção.

Modelo reutilizável:

```markdown
## Novidades

- Descreva as novas funcionalidades.

## Melhorias

- Descreva os aprimoramentos existentes.

## Correções

- Descreva os problemas corrigidos.

## Compatibilidade

- Informe as versões do GNOME efetivamente testadas.

## Observações

- Informe limitações ou orientações importantes.
```

Ao pular versões, a interface agrega as notas das Releases estáveis posteriores à versão instalada e até a versão de destino, em ordem decrescente. Se a versão instalada for desconhecida, são mostradas somente as notas da Release de destino. O atualizador sinaliza quando a paginação ou o histórico não permitem afirmar que a lista está completa. Release sem notas pode ser atualizada se pacote e integridade forem válidos.

## Publicar uma Release compatível com o atualizador

1. Escolha uma versão SemVer ainda não publicada e valide em sessões GNOME reais as versões que pretende declarar.
2. Rode `python3 validate.py`, depois gere com `python3 build.py --version X.Y.Z --tested-shell-versions VERSOES_TESTADAS --output dist/release-vX.Y.Z`, substituindo `VERSOES_TESTADAS` pelos números separados por espaço. Confira ZIPs, UUID, `distribution-version`, `shell-version` exatos e checksums.
3. Teste instalação limpa, atualização e consulta de cotas nas sessões GNOME reais que pretende declarar. Confirme também preservação das preferências e funcionamento do atalho.
4. Crie uma Release no GitHub com tag `vX.Y.Z`, sem marcar “pre-release” ou “draft” para uma versão estável.
5. Anexe cada ZIP gerado para uma família efetivamente validada, usando o nome exato acima, e o `SHA256SUMS` correspondente. Não anexe pacotes não validados como compatíveis.
6. Cole as notas de lançamento no campo de descrição da Release. O atualizador não contém uma cópia fixa: ele busca esse texto na API oficial.
7. Depois da publicação, confira a página e API da Release, faça o download dos assets públicos e valide `sha256sum -c SHA256SUMS`. Não publique uma Release real como parte de tarefas de implementação ou teste.

A consulta de atualizações é manual e a instalação é opcional. Não há verificações periódicas em segundo plano. A API oficial consultada é `https://api.github.com/repos/kassio8/quota-panel-gnome/releases`. O atualizador ignora drafts/pré-lançamentos, escolhe o asset da família correspondente e exige digest SHA-256 do asset ou uma entrada correspondente no manifesto da mesma Release. Não usa `git pull`, a branch `main`, Releases de terceiros nem credenciais do GitHub.

## Teste em sessão GNOME

Em cada versão que será declarada testada:

1. Instale o ZIP apropriado, entre novamente na sessão e ative Quota Panel.
2. Confira indicador, janela de cinco horas, menu, horários, opções de logo e preferências.
3. Teste caminho automático e explícito do Codex CLI, incluindo caminhos com espaços.
4. Confirme ausência de consultas sobrepostas e comportamento após desativar/reativar durante uma consulta.
5. Teste ausência de CLI, falha de autenticação, resposta inválida e timeout.
6. Abra o atalho manualmente; confira versão, notas e link, escolha Agora não e feche a janela. Confirme que não há download ou alteração. Use o ambiente isolado para validar aceite, digest e recuperação. Após publicar a Release estável, valide a migração pelo canal oficial.
7. Confira ciclo de vida do atalho: ativar, desativar, reativar, remover e instalar pelo ZIP e pela fonte.
8. Registre distribuição e versões do GNOME, Shell, GJS, GTK/libadwaita e Codex CLI. Não publique dados de conta ou credenciais.

## Limitações do ciclo de vida do GNOME

No fluxo normal, a extensão cria o atalho em `$XDG_DATA_HOME/applications` ao ativar, remove-o em `disable()` e o recria ao reativar. A remoção do atalho preserva as preferências.

Um encerramento abrupto ou uma falha de limpeza pode deixar um atalho órfão. A próxima ativação reconcilia o atalho. O GNOME não oferece um callback separado para desinstalar uma extensão já desativada. Se o atalho persistir após a desinstalação, remova manualmente `org.kassio8.QuotaPanel.Updater.desktop` do diretório de aplicativos do usuário. O código só remove o atalho legado quando seu conteúdo identifica o instalador anterior do Quota Panel.

## Publicação no GNOME Extensions

Antes de submeter pacotes à loja, valide cada versão declarada e confira as [regras de revisão](https://gjs.guide/extensions/review-guidelines/review-guidelines.html). Publicar no GitHub não implica aprovação na loja.
