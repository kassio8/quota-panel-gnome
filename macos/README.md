# Quota Panel no macOS

A execução por código-fonte declara Python 3.9+ para a lógica Python, mas a interface exige macOS e versões compatíveis de `rumps`/PyObjC. No commit experimental de referência, a matriz validou a lógica em Python 3.9, 3.11 e 3.12; os imports gráficos foram verificados em 3.11 e 3.12. Python 3.9 não é garantia de runtime gráfico atual. Para testar o código-fonte, prefira Python 3.12 com dependências já disponíveis. O aplicativo autocontido tem seu próprio Python 3.12 e não exige Python instalado no Mac.

## Instalação e remoção convencionais

Instalar ou reinstalar a partir do checkout:

```sh
./macos/install.sh
```

O instalador exige macOS e Python 3. Ele prepara uma nova versão em `~/Library/Application Support/QuotaPanel/versions/` antes de substituir o LaunchAgent, e cria o ambiente virtual no caminho definitivo da versão (esses ambientes não são relocáveis). A dependência `rumps==0.4.0` é instalada apenas no ambiente virtual próprio durante uma instalação explicitamente iniciada. O código é validado antes da troca; se o registro falhar, o instalador tenta restaurar o plist e o agente anteriores. O Quota Panel inicia automaticamente no login pelo LaunchAgent `io.github.kassio8.quota-panel`, registrado no domínio `gui/<uid>`. As preferências existentes em `config.json` são preservadas; em instalação nova, os valores padrão funcionam sem criar o arquivo até que sejam salvos.

Desinstalação convencional — remove o agente, o código e os ambientes próprios; mantém preferências e logs:

```sh
./macos/uninstall.sh
```

Desinstalação completa — pede confirmação digitando `REMOVER` antes de qualquer alteração e remove também `config.json`, `codex-path.txt` e os logs próprios conhecidos:

```sh
bash macos/uninstall.sh --purge
```

Cancelar a confirmação não cria nem altera arquivos. As duas modalidades validam o plist e consultam o serviço exato `gui/<uid>/io.github.kassio8.quota-panel`. A verificação usa o código de saída de `launchctl print` (sucesso = registrado; código 113 = serviço não encontrado); outros erros, inclusive domínio GUI indisponível, interrompem a operação. A saída textual de `launchctl print` não é interpretada, pois é diagnóstica e pode mudar entre versões do macOS. Se o agente não puder ser descarregado e confirmado como ausente, a remoção é interrompida antes de apagar arquivos que ele possa estar usando. A remoção usa o manifesto de cada versão, reconhece bytecode `.pyc` de módulos registrados e não atravessa diretórios simbólicos. Links de folha listados no manifesto (como links da venv) podem ser removidos sem seguir o destino; links inesperados e arquivos desconhecidos são preservados e listados. O marcador da versão permanece até que a limpeza termine, permitindo uma nova tentativa. Se houver resíduos relevantes, o comando informa remoção incompleta e retorna código 1; os bloqueios intencionalmente preservados não contam como resíduos. Uma venv do layout legado sem manifesto fica preservada para inspeção, porque não é possível identificar com segurança todos os seus arquivos. Um arquivo de bloqueio de operação pode permanecer em `~/Library/Application Support/QuotaPanel/.installation.lock` para evitar corrida com outra instalação/remoção.

Os arquivos instalados ficam em `~/Library/Application Support/QuotaPanel/versions/`; configurações em `config.json`; o caminho auxiliar do Codex em `codex-path.txt`; o plist em `~/Library/LaunchAgents/io.github.kassio8.quota-panel.plist`; e logs em `~/Library/Logs/QuotaPanel/`. A remoção convencional preserva configuração e logs; `--purge` remove apenas os arquivos conhecidos listados acima. Nunca são alterados os arquivos de credenciais, configurações, histórico ou executável do Codex.

Após preparar e registrar a substituição, a instalação preserva a versão ativa e todas as versões históricas ou resíduos ainda existentes: `bootstrap` confirma somente o registro do agente, não comprova inicialização funcional nem que uma versão anterior é obsoleta. Mesmo após três reinstalações, a primeira versão fica disponível para recuperação. A retenção é deliberadamente conservadora e pode consumir espaço adicional; não apague diretórios históricos manualmente enquanto puderem ser necessários à recuperação. A limpeza de uma candidata revertida continua quando sua identidade e ausência de uso são confirmadas pela transação, e a desinstalação explícita continua removendo versões próprias após confirmar a ausência do agente e dos processos instalados. Uma futura política de retenção limitada exigiria evidência persistente de inicialização saudável e uma referência confiável à última versão funcional; nenhuma dessas evidências existe na arquitetura atual. Uma falha ao listar versões preservadas não desfaz o registro.

A recuperação automática cobre falhas detectadas durante a execução normal do instalador. Se o registro falhar e o estado do agente ou de seus processos não puder ser confirmado, a versão candidata e os recursos necessários ficam preservados; o instalador informa a recuperação incompleta. SIGKILL, queda de energia ou falha do sistema podem interromper o processo entre operações; nesse caso, a versão anterior é mantida sempre que ainda não ocorreu a troca, mas a recuperação pode exigir inspeção manual do plist e das pastas `versions/`. Não apague diretórios manualmente enquanto o LaunchAgent estiver carregado. Esta etapa não foi executada contra um `launchd` real.

Se o Codex estiver fora do PATH, informe seu caminho absoluto nas configurações; o arquivo precisa apontar para um executável. Se o ícone ficar escondido pelo notch, procure os itens extras da barra ou reduza os ícones da barra. Faça login pelo Codex CLI antes de consultar a cota.

Abra **Configurações…** no menu para ajustar o intervalo de atualização (30–900 segundos) e o caminho do Codex CLI. Deixe o caminho vazio para usar a detecção automática. Ao salvar um intervalo diferente, o timer é interrompido, atualizado e reiniciado; o primeiro disparo imediato do rumps é descartado para evitar uma consulta adicional. Uma consulta em andamento não é duplicada e o intervalo novo vale para o próximo ciclo. Salvar sem alterar o intervalo não recria nem reinicia o timer. As alterações só são gravadas ao selecionar **Salvar**; **Cancelar** descarta as alterações e **Restaurar padrões** muda os campos da janela até que sejam salvos.

## Execução temporária para testes

Na raiz do checkout do projeto, execute em um Mac que já tenha Python 3 e as dependências `rumps==0.4.0` e AppKit/PyObjC disponíveis:

```sh
PYTHONPATH=macos python3 -m quota_panel --temporary
```

O modo temporário é explícito e usa dados simulados. Ele não precisa de conta Codex autenticada, não localiza nem executa o Codex CLI e não lê `codex-path.txt` da instalação convencional. O título da barra começa com `SIM ·` e o menu identifica os resultados como **DADOS SIMULADOS**. **Atualizar agora** gera novos percentuais; **Simular carregamento** mantém o estado de carregamento por alguns segundos; **Simular falha** mostra um erro fictício. Abra **Configurações…** para testar a janela, salvar preferências temporárias, cancelar ou restaurar os padrões.

Nenhum instalador é executado. O modo não registra LaunchAgent, não ativa inicialização automática e não cria atalhos ou logs permanentes. Cada execução cria um diretório privado exclusivo `quota-panel-test-*` sob o diretório temporário do sistema. O arquivo `support/config.json` só surge quando as preferências são salvas. Ao sair pelo item **Sair**, ou ao receber SIGINT/SIGTERM, a aplicação interrompe seus timers e o atraso simulado em andamento, fecha a janela de configurações e remove somente o diretório identificado como pertencente àquela execução. Se a inicialização falhar, a rotina também tenta remover o diretório criado.

Para encerrar, prefira **Sair** no menu ou use Ctrl+C no Terminal que iniciou a aplicação. Após o encerramento, liste possíveis resíduos com:

```sh
find "$(python3 -c 'import tempfile; print(tempfile.gettempdir())')" -maxdepth 1 -type d -name 'quota-panel-test-*' -print
```

O nome de cada diretório é único; não remova diretórios de outras execuções. A limpeza concluída não é repetida. Uma falha de I/O permite no máximo uma segunda tentativa, com nova verificação de identidade e marcador. Se a propriedade não puder ser confirmada (inclusive se uma falha parcial tiver removido o marcador), a remoção é recusada e os resíduos ficam preservados. Se a limpeza continuar incompleta, a aplicação informa o erro antes de pedir a saída nativa; quando o fluxo Python retorna normalmente, a saída temporária indica falha com código diferente de zero. No encerramento direto de Cocoa não há garantia de controle do código de saída pelo Python. Encerramento forçado (por exemplo, SIGKILL), falha do sistema ou perda abrupta de energia pode impedir a rotina de limpeza; nesse caso, confira o marcador `.quota-panel-temporary-session` antes de remover manualmente apenas o diretório correspondente.

Esse modo não é autocontido: não instala nem fornece Python, `rumps` ou PyObjC. Se as dependências já não estiverem disponíveis no Mac, não instale nada automaticamente; use um ambiente Python que já as tenha ou encerre o teste. Os dados são simulados e não validam a comunicação real com o Codex nem a aparência da interface no macOS. Este modo não oferece consulta real: uma futura opção para isso teria de ser separada e deixar explícito que o Codex CLI pode acessar credenciais e produzir efeitos fora do diretório temporário.

Na execução convencional, o aplicativo continua usando as preferências permanentes e o Codex CLI autenticado. A execução temporária guarda preferências apenas na pasta privada daquela sessão e as remove ao encerrar; ela não substitui a instalação convencional.

## Ciclo de vida e segurança operacional

A execução convencional usa um bloqueio consultivo mantido pelo descritor aberto em `~/Library/Application Support/QuotaPanel/.instance.lock`. Uma segunda instância convencional encerra sem abrir outro menu; o arquivo de bloqueio pode continuar no disco sem representar uma instância ativa. A trava é liberada pelo sistema quando o processo termina, inclusive após uma falha abrupta. O modo `--temporary` não usa esse bloqueio: sessões temporárias independentes podem coexistir entre si e com a instalação convencional.

Prefira **Sair** no menu ou Ctrl+C no Terminal. SIGINT e SIGTERM iniciam o encerramento, param os timers, fecham a janela de configurações e cancelam a consulta em andamento. Consultas são executadas em um grupo de processos próprio; o cancelamento sinaliza somente esse grupo. A consulta automática e a manual não se sobrepõem. O encerramento explícito espera até um segundo pela consulta. Se o worker ainda estiver finalizando, a interface continua no loop com um timer de conclusão, sem novas consultas; após a finalização do worker, limpa a sessão temporária ou libera o bloqueio e só então pede o encerramento nativo. `before_quit` também tenta completar a limpeza quando Cocoa inicia o encerramento diretamente. No rumps 0.4.0, esse evento vem de `applicationWillTerminate`, uma notificação síncrona que não pode adiar a saída nativa. Por isso, nesse caminho e após o retorno do loop, a aplicação verifica a finalização do worker com esperas individuais de até um segundo e avisa uma vez se a espera se prolongar; a finalização do processo filho usa a mesma estratégia após SIGKILL. Um processo preso no kernel ainda pode impedir o término por tempo indeterminado: abandonar esse processo para obter um limite global seria inseguro, e o bloqueio fica mantido até a finalização do worker. Pelo menu e sinais, a espera pelo worker é cooperativa por meio do timer de conclusão, sem bloquear indefinidamente a interface. SIGINT e SIGTERM solicitam a saída pelo loop; os handlers Mach de PyObjC são registrados depois dos handlers próprios do rumps. Não é necessário que `app.run()` retorne para executar a limpeza essencial. Uma solução futura para saída nativa assíncrona exigiria integração testada do delegate `applicationShouldTerminate:` do Cocoa (com `NSTerminateLater` e `replyToApplicationShouldTerminate:`), inclusive no modo modal do run loop; não foi implementada nesta etapa. A rotina não força a liberação do bloqueio antes da finalização do worker. Uma falha ao liberar o descritor é informada como incompleta, sem repetir um fechamento de estado incerto; o sistema encerra os descritores restantes quando o processo termina. O LaunchAgent usa `KeepAlive` condicionado a falha (`SuccessfulExit: false`), então uma saída normal pelo item **Sair** não deve reiniciar o aplicativo. A interpretação do comportamento de `launchd`, da saída normal e dos sinais ainda precisa ser confirmada em um Mac real.

As preferências são limitadas a 1 MiB, lidas como arquivo regular do usuário e recusadas se o arquivo ou a pasta forem links simbólicos/inseguros. Salvamentos usam arquivo temporário privado e substituição atômica, preservam campos desconhecidos válidos e detectam se o arquivo mudou desde a abertura da janela. Se houver conflito, JSON inválido ou falha de gravação, o conteúdo original é mantido e a janela informa o erro. Como editores externos não participam de um bloqueio compartilhado, permanece uma janela de corrida muito pequena entre a última verificação e a substituição atômica; não edite o JSON externamente enquanto a janela estiver aberta.

Na instalação e remoção, o gerenciador consulta somente o serviço exato do Quota Panel. `launchctl print` com retorno 0 indica serviço registrado; 113 é tratado como `ENOSERVICE`; qualquer outro código é estado desconhecido e interrompe a operação. A saída textual não é usada como API. Antes de apagar ou trocar os arquivos da versão instalada, o gerenciador também procura processos que apontem para o Python instalado do Quota Panel; se não puder confirmar que terminaram, preserva os arquivos. A inicialização convencional obtém um bloqueio compartilhado de `.installation.lock` antes de tentar `.instance.lock`; instalador e desinstalador mantêm o primeiro bloqueio exclusivo até concluir a transação. A aplicação iniciada pelo novo agente aguarda até 30 segundos pela operação em vez de se confundir com uma duplicata. Se exceder esse prazo, sai com erro, permitindo nova tentativa pelo LaunchAgent; duplicatas legítimas ainda saem normalmente. Os arquivos `.instance.lock` e `.installation.lock` permanecem após `--purge` para evitar corridas de inode. Não remova esses bloqueios manualmente enquanto houver operações ou instâncias em andamento.

Falhas detectadas durante a execução normal acionam tentativa de recuperação, mas não há garantia de recuperação após SIGKILL, queda de energia ou falha do sistema. Nesses casos, podem permanecer uma versão de estágio, um plist ou bloqueios de operação; não remova arquivos enquanto o agente puder estar carregado. Se o estado do LaunchAgent ou dos processos não puder ser determinado, a ferramenta deve interromper a remoção e preservar os dados. Logs permanentes não têm rotação automática nesta etapa; embora a aplicação não grave respostas da conta nem credenciais, uma saída repetitiva do processo pode fazer os arquivos de log crescerem.

Os testes executados no Linux usam mocks para `launchctl`, processos e interface. Eles verificam lógica e proteções do código, mas não comprovam semântica de `launchd`, comportamento do `ps` do macOS, apresentação AppKit/rumps, sinais na barra de menus, compatibilidade com versões do macOS ou encerramento real do Codex CLI. Antes de distribuir, valide em Mac: duas instâncias convencionais, coexistência com sessões temporárias, Sair sem reinício, encerramento durante consulta, reinstalação/rollback, remoção com agente ativo e estados 0/113/erro de `launchctl`.

## Aplicativo autocontido experimental (`.app`)

O checkout também contém uma configuração experimental de build com **PyInstaller 6.22.3**, em modo `onedir` e `windowed`. O empacotador gera um bundle `.app` com runtime Python e os módulos necessários; o executável externo **Codex CLI continua sendo uma dependência separada** e não é copiado para o bundle. Essa opção foi escolhida porque PyInstaller documenta diretamente a geração de bundle macOS, aceita ajustes de Info.plist e arquitetura alvo e suporta imports ocultos por spec. `py2app` também gera bundles e integra com AppKit, mas exigiria manter uma segunda configuração de empacotamento própria; nesta etapa mantemos apenas PyInstaller. PyInstaller não é compilador cruzado: cada arquitetura precisa de build próprio e nativo. Consulte a [documentação do PyInstaller](https://pyinstaller.org/en/stable/usage.html), [spec files](https://pyinstaller.org/en/stable/spec-files.html) e a [documentação do py2app](https://py2app.readthedocs.io/en/latest/).

As dependências do runtime e do build estão fixadas em `macos/requirements-build.txt`: `rumps==0.4.0`, PyObjC 13.1, PyInstaller 6.22.3, `pyinstaller-hooks-contrib==2026.11` e versões fixas das dependências diretas do freezer. O hook contrib acompanha a versão atual do PyInstaller, conforme a recomendação do projeto. Use Python 3.12 em um Mac. Os pins estabilizam a seleção de dependências, mas não prometem builds binariamente idênticos entre runners/macOS diferentes. O ambiente local não instala nada automaticamente. Para compilar, crie um ambiente separado e instale os requisitos explicitamente:

```sh
python3.12 -m venv "$HOME/.cache/quota-panel-build-venv"
"$HOME/.cache/quota-panel-build-venv/bin/python" -m pip install -r macos/requirements-build.txt
"$HOME/.cache/quota-panel-build-venv/bin/python" macos/build/build_app.py --arch "$(uname -m)"
```

O script aceita somente macOS e CPython 3.12 nativo (`arm64` ou `x86_64`), recusa destino já existente e produz `Quota Panel.app` e um ZIP em `macos/dist/<arquitetura>/`. Os dados de licença do projeto e avisos de rumps/PyObjC são incluídos nos recursos do bundle. Os diretórios gerados são ignorados pelo Git por regras restritas à pasta `macos/`. O script não modifica a instalação pessoal. O ZIP é criado com `ditto` para preservar a estrutura do bundle, links simbólicos e metadados do macOS.

O ponto de entrada usa `quota_panel.__version__` como única fonte de versão, atribui o bundle ID `io.github.kassio8.quota-panel` e configura `LSUIElement` para comportamento de aplicativo de barra de menus sem presença no Dock. É um ajuste de metadados, não prova de que rumps, AppKit, Finder, janela de configurações ou permissões de acessibilidade funcionem corretamente no bundle; esses comportamentos precisam ser observados em macOS. Não há ícone próprio nesta etapa.

### Intel e Apple Silicon

Gere um bundle nativo separado para cada arquitetura:

```sh
python3 macos/build/build_app.py --arch arm64
python3 macos/build/build_app.py --arch x86_64
```

Cada comando exige que o Python em execução corresponda à arquitetura solicitada. O workflow usa `macos-15` para arm64 e `macos-15-intel` para x86_64, conforme os rótulos de runner documentados atualmente pelo [GitHub](https://docs.github.com/en/actions/reference/runners/github-hosted-runners). Não geramos `universal2`. PyInstaller documenta que o aplicativo construído é compatível com a versão do macOS usada no build e versões posteriores; portanto, esses runners indicam uma compatibilidade pretendida conservadora a partir do macOS 15, com builds experimentais iniciais concluídos, mas ainda pendente de validação operacional. Não configuramos `LSMinimumSystemVersion` para simular suporte anterior. Os runners, a disponibilidade e os rótulos podem mudar; o workflow também verifica `uname -m` antes de compilar.

O workflow `.github/workflows/macos-package.yml` é separado do workflow da suíte. Ele aceita `workflow_dispatch` e push somente para `macos`; um gate leve no runner Ubuntu autoriza o job macOS apenas para dispatch na referência `macos` ou para um push cujo **commit de ponta** contém exatamente `[macos-package]` (diferencia maiúsculas/minúsculas). Pushes comuns executam somente esse gate leve neste workflow e pulam o empacotamento; o workflow de testes `.github/workflows/macos.yml` ainda pode executar por seus próprios gatilhos, sem depender do marcador. O GitHub exige que o arquivo esteja na branch padrão para mostrar o botão manual na UI; sem alterar `main`, o primeiro push marcado é a rota prevista para executar o bundle. Consulte a [documentação de acionamento manual](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow). O gate exige a referência `macos`; o workflow usa permissão `contents: read` e não publica Releases.

No runner descartável, o workflow instala os requisitos fixados, executa a suíte Python, compila o bundle, valida Info.plist/Mach-O/dependências, verifica tanto a integridade quanto o identificador de assinatura ad-hoc, executa `--smoke-test`, testa a extração do ZIP e seus links/permissões, cria SHA-256 e disponibiliza ZIP e checksum por 14 dias. O checksum é gerado a partir da pasta dos artifacts, contém apenas o nome do ZIP e é conferido com `shasum -a 256 -c` antes do upload. O smoke test importa `rumps`, AppKit, Foundation e os módulos de aplicação/configurações/modo temporário sem instanciar a interface; não grava configurações, não consulta o Codex e não testa desenho visual. O workflow de testes [49178241289](https://github.com/kassio8/quota-panel-gnome/actions/runs/49178241289) e o de empacotamento [49178241438](https://github.com/kassio8/quota-panel-gnome/actions/runs/49178241438) concluíram com sucesso para o commit `4b736d4cf6df1be10320eee941ddc886bcf2c037`, incluindo os dois jobs Intel e Apple Silicon e a matriz de testes. Os primeiros artefatos foram gerados antes das correções de estabilização da Etapa 7.4, não contêm estas correções e não devem ser distribuídos. A distribuição permanece suspensa até nova validação. Nenhum novo build ou workflow foi acionado nesta etapa.

### Abrir e testar

Em execução normal, abra `Quota Panel.app` pelo Finder. O aplicativo usa as preferências permanentes em `~/Library/Application Support/QuotaPanel/config.json` e continua procurando o Codex CLI fora do bundle. A busca contempla PATH reduzido de aplicativos iniciados pelo Finder e diretórios já suportados, incluindo Homebrew, NVM e locais de usuário; um caminho personalizado pode ser informado nas Configurações. O Codex CLI não é embutido, instalado ou autenticado pelo Quota Panel. O app não registra LaunchAgent nem altera itens de início de sessão ao ser aberto.

Para validar uma sessão simulada sem acesso às credenciais ou à consulta real, execute no Terminal do Mac:

```sh
"macos/dist/arm64/Quota Panel.app/Contents/MacOS/Quota Panel" --temporary
```

Use `x86_64` no caminho para o bundle Intel. Esse comando é para teste explícito; o Finder abre o modo normal. Saia pelo item **Sair** para fechar a janela, parar timers e remover apenas os dados temporários pertencentes à sessão. A limpeza pode não ocorrer após encerramento forçado ou falha do sistema, conforme descrito na seção de modo temporário.

O smoke test interno, executado pelo workflow sem interface, é:

```sh
"macos/dist/arm64/Quota Panel.app/Contents/MacOS/Quota Panel" --smoke-test
```

O aplicativo empacotado e o código-fonte compartilham o bloqueio permanente de instância. Se uma instância já estiver ativa, a segunda execução encerra sem abrir outro menu; ela retorna como saída bem-sucedida para que o LaunchAgent existente, configurado para manter o app após falha, não fique reiniciando uma execução duplicada. O bundle não remove nem migra uma instalação anterior. A execução empacotada não habilita início automático; uma instalação convencional existente pode continuar iniciando pelo LaunchAgent.

### Assinatura, Gatekeeper e limites

PyInstaller tenta assinar o bundle localmente de forma ad-hoc quando não há identidade de assinatura configurada. Isso não é assinatura Developer ID, não identifica um desenvolvedor perante o Gatekeeper e não substitui notarização. Os artifacts são experimentais e não devem ser tratados como distribuição pública pronta. Não desative o Gatekeeper e não remova a quarentena como procedimento padrão. Uma distribuição pública futura exigirá decisão própria sobre Developer ID, hardened runtime, entitlements e notarização. Consulte a [documentação da Apple para `LSUIElement`](https://developer.apple.com/documentation/bundleresources/information-property-list/lsuielement) e a [licença/exceção do PyInstaller](https://pyinstaller.org/en/stable/license.html).

O ambiente atual é Linux: os scripts, a configuração e a lógica Python podem ser inspecionados e testados, mas o build, a assinatura ad-hoc, `plutil`, `lipo`, `otool`, `codesign`, `ditto`, o início pelo Finder, o comportamento do Gatekeeper e a interface não foram executados aqui. A expectativa de macOS 15 para os runners não é compatibilidade operacional comprovada. Os primeiros builds confirmaram a construção e as verificações automatizadas nos runners, não a aparência, os atalhos de edição nem a execução e encerramento em um Mac de uso real.

## Testes automatizados e integração contínua

Execute a suíte Python na raiz do repositório:

```sh
PYTHONPATH=macos python3 -m unittest discover -s macos/tests -v
```

Os testes unitários usam a biblioteca padrão do Python, ferramentas de sistema existentes (`ps`), diretórios temporários, mocks e processos Python controlados pela própria suíte. Não requerem conta Codex autenticada, não chamam instalador/desinstalador e não registram LaunchAgents. No Linux, AppKit/rumps e a interface real não são iniciados. O teste de gramática usa `ast.parse(..., feature_version=(3, 9))`; ele é uma verificação estática e não substitui executar a suíte no próprio Python 3.9. O renderizador e timer são exercitados com doubles que reproduzem a chave por título, o setter ativo e a emissão de `before_quit` da versão 0.4.0. A referência foi o [commit de publicação de 0.4.0 do rumps](https://github.com/jaredks/rumps/blob/e70431e7e1fb23c3a310afdc8bd5ccae9f3e1b00/rumps/rumps.py). No Mac com as dependências já disponíveis, a verificação opcional de objetos `NSMenu` reais pode ser executada sem iniciar a barra de menus:

```sh
QUOTA_PANEL_NATIVE_MENU_TEST=1 PYTHONPATH=macos python3 -m unittest macos.tests.test_app_lifecycle.AppLifecycleTests.test_native_menu_preserves_duplicate_visual_rows -v
```

A verificação é ignorada no Linux e em execuções locais sem a variável. No CI macOS, a suíte habilita automaticamente `QUOTA_PANEL_NATIVE_MENU_TEST=1` em Python 3.11/3.12 nas duas arquiteturas e nos dois jobs de empacotamento (Python 3.12). Python 3.9 mantém o skip gráfico. A verificação exige objetos `NSMenu` e `NSMenuItem` reais e falha se rumps/AppKit não estiverem disponíveis no ambiente habilitado; não instancia a barra de menus nem abre janelas. Ela não substitui o teste visual.

O workflow `.github/workflows/macos.yml` executa apenas em push para `macos` e em pull requests destinados a `macos`, com permissão `contents: read`. A matriz roda a suíte em Python 3.9, 3.11 e 3.12 nos rótulos `macos-15` (Apple Silicon/arm64) e `macos-15-intel` (Intel/x86_64). Em Python 3.11 e 3.12 instala `rumps==0.4.0` somente no runner descartável, executa a verificação real de NSMenu e importa AppKit/rumps sem abrir janela; Python 3.9 valida a suíte Python sem instalar PyObjC. Essa separação é intencional: o projeto declara Python 3.9+, mas a documentação atual do [PyObjC](https://pyobjc.readthedocs.io/en/latest/supported-platforms.html) indica suporte mantido a partir do Python 3.11 e identifica uma versão antiga como a última utilizável em 3.9. Portanto, gramática e lógica Python 3.9 não comprovam suporte atual da interface nativa nessa versão; a compatibilidade declarada precisa ser reavaliada em uma etapa própria. O workflow também valida um plist temporário com `plutil` sem registrar o agente e verifica a sintaxe dos scripts shell. Não instancia a aplicação, não usa credenciais, não executa operações de instalação e não publica artefatos. Consulte a [referência atual dos runners hospedados pelo GitHub](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), pois rótulos e arquiteturas podem mudar.

### Checklist manual cumulativo para um Mac

Repita a lista em um Mac Intel e no MacBook Air M1 (arm64) e registre a versão do macOS e Python usados. Marque cada item somente depois de executá-lo:

- [ ] **Configurações:** abrir, trazer a janela existente à frente, fechar e reabrir; salvar valores mínimo/máximo, testar caminho automático e personalizado; cancelar, fechar sem salvar e restaurar padrões; verificar conflito externo, JSON inválido e erro de gravação sem substituir o original.
- [ ] **Interface:** conferir AppKit/rumps em tema claro e escuro, acessibilidade básica, menu e janela sem criar janelas duplicadas. Confirmar cabeçalhos e linhas repetidas com a verificação `NSMenu` opcional acima e observar um bucket na interface simulada. Os testes automatizados não validam desenho visual.
- [ ] **Atalhos de edição:** colocar o cursor em cada `NSTextField` da janela, selecionar texto, testar Cmd+A/C/X/V com texto fictício, conferir o foco, alternar entre os campos e cancelar. Repetir por código-fonte e pelo bundle quando houver um novo build. A janela ativa o app em política acessória; não há menu principal de edição explícito, e não foi confirmado que os atalhos falhem. A entrega de key equivalents depende de AppKit/first responder; por isso não foi feita alteração especulativa.
- [ ] **Modo temporário:** iniciar com `--temporary`, confirmar marcação visual simulada, testar atualizar/carregamento/falha e preferências isoladas; iniciar duas sessões e uma instância normal em paralelo; sair pelo menu, Ctrl+C, SIGINT e SIGTERM, inclusive durante carregamento e com configurações abertas; verificar que somente a pasta da sessão foi removida.
- [ ] **Timer:** salvar 900 → 30 e 30 → 900 segundos, observar o próximo ciclo; repetir durante consulta simulada e salvar sem mudança/cancelar, sem consultas simultâneas nem disparos imediatos duplicados.
- [ ] **Instalação:** em uma conta de teste limpa, observar primeira instalação e inicialização no login; reinstalar três vezes e verificar inicialização efetiva após liberação dos bloqueios, retenção das versões históricas (inclusive a primeira), preservação das preferências e resíduos desconhecidos informados. Não execute esse cenário na conta de desenvolvimento sem planejar a reversão.
- [ ] **LaunchAgent:** observar estado ausente/carregado, inicialização, saída normal sem reinício, falha de registro e recuperação. Confirmar os retornos de `launchctl` no macOS utilizado; testes mockados não validam o significado real do retorno 113.
- [ ] **Consulta e encerramento:** com um executável de teste sem credenciais, simular resposta, timeout e processo que ignora SIGTERM; confirmar encerramento do processo e da interface sem espera indefinida. Não usar o Codex CLI autenticado nesta validação da suíte.
- [ ] **Desinstalação:** em instalação descartável, testar remoção convencional, cancelamento e `--purge`; verificar ausência de bytecode e versões conhecidas, preservação de dados desconhecidos/conta Codex e tentativas repetidas após resolver resíduos; confirmar que somente os bloqueios previstos permanecem e sessões temporárias abertas continuam intactas.
- [ ] **Recuperação:** provocar falhas somente com fixtures/ambiente descartável e conferir que plist, versão anterior e configurações permanecem quando o estado do agente for desconhecido.

Até esses passos serem executados, a matriz do Actions fornece validação automatizada em VMs macOS, não validação visual em um Mac de uso pessoal nem prova de todos os comportamentos do `launchd` no computador do usuário.
