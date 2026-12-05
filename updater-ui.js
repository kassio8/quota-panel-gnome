// Standalone GTK4/libadwaita interface. Release notes are displayed as inert text.
import Adw from 'gi://Adw?version=1';
import Gdk from 'gi://Gdk?version=4.0';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk?version=4.0';
import Pango from 'gi://Pango';

const UUID = 'codex-quota@kassio8';
const dataDir = GLib.get_user_data_dir();
const updaterDir = GLib.build_filenamev([dataDir, 'quota-panel-updater']);
const installDir = GLib.build_filenamev([dataDir, 'gnome-shell', 'extensions', UUID]);
const backend = GLib.build_filenamev([updaterDir, 'updater.py']);
const app = new Adw.Application({application_id: 'org.kassio8.QuotaPanel.Updater'});
let window;
let contentBox;
let root;
let installing = false;

function label(text) {
    return new Gtk.Label({label: text, xalign: 0, wrap: true, wrap_mode: Pango.WrapMode.WORD_CHAR});
}

function sizePage(reading = false) {
    const display = window.get_display();
    const monitor = (window.get_surface() && display.get_monitor_at_surface(window.get_surface()))
        || display.get_monitors().get_item(0);
    const geometry = monitor?.get_geometry();
    const width = Math.min(reading ? 580 : 440, Math.floor((geometry?.width ?? 800) * 0.92));
    const minimumWidth = Math.min(width, 360);
    root.set_size_request(-1, -1);
    const [minimumHeight] = root.measure(Gtk.Orientation.VERTICAL, minimumWidth);
    root.set_size_request(minimumWidth, minimumHeight);
    const [, naturalHeight] = root.measure(Gtk.Orientation.VERTICAL, width);
    const height = reading ? naturalHeight + 180 : naturalHeight;
    window.set_default_size(width, Math.min(height, Math.floor((geometry?.height ?? 700) * 0.84)));
}

function resetPage(title) {
    window.set_title(title);
    while (contentBox.get_first_child())
        contentBox.remove(contentBox.get_first_child());
}

function closeButton() {
    const button = new Gtk.Button({label: 'Fechar', halign: Gtk.Align.END});
    button.connect('clicked', () => app.quit());
    return button;
}

function showStatus(title, message, {activity, close = true, details} = {}) {
    resetPage(title);
    contentBox.append(label(message));
    if (details) {
        const description = label(details);
        description.set_selectable(true);
        const scroll = new Gtk.ScrolledWindow({child: description,
            hscrollbar_policy: Gtk.PolicyType.NEVER, vscrollbar_policy: Gtk.PolicyType.AUTOMATIC,
            propagate_natural_height: true, min_content_height: 56, max_content_height: 180, vexpand: true});
        contentBox.append(scroll);
    }
    if (activity)
        contentBox.append(activity);
    if (close)
        contentBox.append(closeButton());
    sizePage();
}

function runBackend(args, callback) {
    let proc;
    try {
        proc = Gio.Subprocess.new(args, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        proc.communicate_utf8_async(null, null, (source, result) => {
            try {
                const [ok, out, err] = source.communicate_utf8_finish(result);
                callback(ok && source.get_successful(), out ?? '', err ?? '');
            } catch (error) {
                callback(false, '', String(error));
            }
        });
    } catch (error) {
        callback(false, '', String(error));
    }
}

function safeNotes(body) {
    if (!body || !body.trim())
        return 'Não foram disponibilizadas notas de lançamento para esta versão.';
    // Keep readable Markdown structure while neutralizing HTML and link destinations.
    return body.replace(/```[\s\S]*?```/g, '[bloco de código omitido]')
        .replace(/<[^>]*>/g, '')
        .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
        .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '$1')
        .replace(/^#{1,6}\s*/gm, '')
        .replace(/[*_`]/g, '')
        .slice(0, 40000);
}

function safeMarkdown(info) {
    const entries = Array.isArray(info.notes) ? info.notes : [{version: info.version, body: info.body}];
    if (info.unknown_installed)
        return `Versão ${info.version}\n${safeNotes(info.body)}`;
    return entries.map(item => `Versão ${item.version}\n${safeNotes(item.body)}`).join('\n\n');
}

function checkForUpdates() {
    showStatus('Quota Panel', 'Verificando Releases oficiais do GitHub…', {
        activity: new Gtk.Spinner({spinning: true, halign: Gtk.Align.START}), close: false,
    });
    runBackend(['python3', backend, 'check', '--target', installDir], (ok, output, err) => {
        let info;
        try { info = JSON.parse(output); } catch (_error) {
            showStatus('Falha na verificação', 'Não foi possível verificar se há atualizações.', {
                details: err || (output ? 'Resposta inválida do atualizador.' : 'Python 3 não pôde executar o atualizador.'),
            });
            return;
        }
        if (!ok || info.status === 'error') {
            showStatus('Falha na verificação', 'Não foi possível verificar se há atualizações.', {
                details: info.message || err || 'Falha ao consultar Releases.',
            });
            return;
        }
        if (info.status !== 'available') {
            showStatus('Quota Panel', info.status === 'unsupported' || info.status === 'busy'
                ? info.message
                : 'Não há atualização estável compatível disponível.');
            return;
        }
        renderOffer(info);
    });
}

function renderOffer(info) {
    resetPage('Atualização disponível');

    const summary = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 4});
    summary.append(label('Uma nova versão estável do Quota Panel está pronta para instalar.'));
    summary.append(label(`Versão instalada: ${info.unknown_installed ? 'não identificada' : info.installed}`));
    summary.append(label(`Versão disponível: ${info.version}`));
    if (info.incomplete) {
        const warning = label('Histórico incompleto. Algumas notas de lançamento podem estar ausentes.');
        warning.add_css_class('dim-label');
        summary.append(warning);
    }
    contentBox.append(summary);

    const title = label('O que há de novo');
    title.add_css_class('heading');
    contentBox.append(title);
    const view = new Gtk.TextView({editable: false, cursor_visible: false, wrap_mode: Gtk.WrapMode.WORD_CHAR,
        left_margin: 10, right_margin: 10, top_margin: 8, bottom_margin: 8});
    view.buffer.text = safeMarkdown(info);
    const scroll = new Gtk.ScrolledWindow({vexpand: true, min_content_height: 48,
        hscrollbar_policy: Gtk.PolicyType.NEVER, vscrollbar_policy: Gtk.PolicyType.AUTOMATIC, child: view});
    scroll.update_property([Gtk.AccessibleProperty.LABEL], ['Notas de lançamento']);
    contentBox.append(scroll);

    const footer = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 4});
    if (/^https:\/\/github\.com\/kassio8\/quota-panel-gnome\/releases\/tag\//.test(info.url)) {
        const release = new Gtk.LinkButton({uri: info.url, label: 'Consultar Release no GitHub', halign: Gtk.Align.START});
        footer.append(release);
    }
    const optional = label('A atualização é opcional.');
    optional.add_css_class('dim-label');
    footer.append(optional);
    const actions = new Gtk.Box({orientation: Gtk.Orientation.HORIZONTAL, spacing: 8, halign: Gtk.Align.END});
    const cancel = new Gtk.Button({label: 'Agora não'});
    const update = new Gtk.Button({label: 'Atualizar', css_classes: ['suggested-action']});
    cancel.connect('clicked', () => app.quit());
    update.connect('clicked', () => beginInstall(info));
    actions.append(cancel);
    actions.append(update);
    footer.append(actions);
    contentBox.append(footer);
    sizePage(true);
}

function beginInstall(info) {
    if (installing)
        return;
    installing = true;
    const progress = new Gtk.ProgressBar();
    progress.update_property([Gtk.AccessibleProperty.LABEL], ['Atualização em andamento']);
    showStatus('Atualização em andamento', 'Baixando, validando e instalando o pacote… Aguarde a conclusão.',
        {activity: progress, close: false});
    progress.pulse();
    const pulseId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
        progress.pulse();
        return GLib.SOURCE_CONTINUE;
    });
    let filename;
    try {
        const [fd, created] = GLib.file_open_tmp('quota-panel-release-XXXXXX');
        GLib.close(fd);
        filename = created;
        GLib.file_set_contents(filename, JSON.stringify(info));
    } catch (error) {
        GLib.Source.remove(pulseId);
        if (filename)
            GLib.unlink(filename);
        installing = false;
        showStatus('Falha na atualização', 'Não foi possível iniciar a instalação. Nenhum pacote foi instalado.',
            {details: String(error)});
        return;
    }
    runBackend(['python3', backend, 'install', '--target', installDir, '--info', filename], (ok, output, err) => {
        GLib.Source.remove(pulseId);
        GLib.unlink(filename);
        installing = false;
        let result = {};
        try { result = JSON.parse(output); } catch (_error) { }
        if (!ok || result.status !== 'installed') {
            showStatus('Falha na atualização', 'Não foi possível concluir a atualização.',
                {details: result.message || err || 'O atualizador não informou o estado final da instalação.'});
            return;
        }
        showStatus('Atualização concluída',
            `Versão instalada: ${result.version}\nSaia e entre novamente na sessão para carregar os arquivos atualizados.`);
    });
}

app.connect('activate', () => {
    window = new Adw.ApplicationWindow({application: app, title: 'Quota Panel'});
    const header = new Adw.HeaderBar();
    header.pack_start(new Gtk.Image({file: GLib.build_filenamev([updaterDir, 'quota-panel-color.svg']), pixel_size: 24}));
    root = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL});
    root.append(header);
    contentBox = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 8,
        margin_top: 12, margin_bottom: 12, margin_start: 16, margin_end: 16});
    root.append(contentBox);
    window.set_content(root);
    window.connect('close-request', () => installing);
    checkForUpdates();
    window.present();
});
app.run([]);
