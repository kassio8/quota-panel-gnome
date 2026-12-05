// Appended only to the disposable UI copy by manual_updater_gui.py.
import System from 'system';

const scenario = GLib.getenv('QUOTA_TEST_SCENARIO');
const action = GLib.getenv('QUOTA_TEST_ACTION');
let phase = 'checking';
let observedTitle;
let initialHeight;
let frames = 0;
const started = GLib.get_monotonic_time();

function requireLayout(condition, message) {
    if (!condition)
        throw new Error(message);
}

function widgets(container) {
    const result = [];
    for (let child = container.get_first_child(); child; child = child.get_next_sibling()) {
        if (!child.get_mapped())
            continue;
        result.push(child);
        if (child instanceof Gtk.Box)
            result.push(...widgets(child));
    }
    return result;
}

function visibleBounds(widget) {
    const [ok, bounds] = widget.compute_bounds(window);
    const [contentOk, area] = root.compute_bounds(window);
    requireLayout(ok && contentOk && bounds.get_width() > 0 && bounds.get_height() > 0
        && bounds.get_x() >= area.get_x() - 1 && bounds.get_y() >= area.get_y() - 1
        && bounds.get_x() + bounds.get_width() <= area.get_x() + area.get_width() + 1
        && bounds.get_y() + bounds.get_height() <= area.get_y() + area.get_height() + 1
        && bounds.get_y() + bounds.get_height() <= window.get_height() + 1,
    `${widget.label ?? widget.constructor.name} fora da janela (${bounds.get_y()} + ${bounds.get_height()} > ${window.get_height()})`);
    if (widget instanceof Gtk.Label)
        requireLayout(widget.get_layout().get_pixel_size()[1] <= widget.get_height(), `Texto cortado: ${widget.label}`);
}

GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
    try {
        requireLayout(GLib.get_monotonic_time() - started < 12e6, `Tempo limite no estado ${phase}`);
        if (!window?.get_mapped())
            return GLib.SOURCE_CONTINUE;
        const title = window.get_title();
        const items = widgets(contentBox);
        const find = (type, text) => items.find(widget => widget instanceof type && (!text || widget.label === text));
        const button = text => {
            const widget = find(Gtk.Button, text);
            requireLayout(widget?.get_sensitive() && widget.get_focusable(), `Ação indisponível: ${text}`);
            return widget;
        };
        if (observedTitle !== title) {
            observedTitle = title;
            frames = 0;
        }
        if (++frames < 3)
            return GLib.SOURCE_CONTINUE;
        items.forEach(visibleBounds);
        const size = `${window.get_width()} × ${window.get_height()}`;
        if (phase === 'checking') {
            requireLayout(find(Gtk.Spinner)?.spinning, 'Indicador de consulta ausente');
            print(`Consulta: ${size}`);
            phase = 'offer';
        } else if (phase === 'offer' && scenario === 'none' && find(Gtk.Button, 'Fechar')) {
            requireLayout(items.some(w => w instanceof Gtk.Label && w.label.includes('Não há atualização')), 'Mensagem ausente');
            print(`Sem atualização: ${size}`);
            button('Fechar').emit('clicked');
            return GLib.SOURCE_REMOVE;
        } else if (phase === 'offer' && title === 'Atualização disponível') {
            const notes = find(Gtk.ScrolledWindow);
            requireLayout(notes && button('Agora não') && button('Atualizar'), 'Oferta incompleta');
            if (scenario === 'long') {
                const adjustment = notes.get_vadjustment();
                requireLayout(adjustment.upper > adjustment.page_size, 'Notas extensas sem rolagem');
                adjustment.value = adjustment.upper - adjustment.page_size;
            }
            initialHeight = window.get_height();
            print(`Oferta inicial: ${size}`);
            const [width, height] = root.get_size_request();
            window.set_default_size(width, height);
            frames = 0;
            phase = 'small';
        } else if (phase === 'small') {
            requireLayout(window.get_height() < initialHeight, 'A janela não foi reduzida');
            print(`Oferta reduzida: ${size}`);
            if (action === 'update' || action === 'error') {
                button('Atualizar').emit('clicked');
                phase = 'installing';
            } else {
                if (action === 'decline')
                    button('Agora não').emit('clicked');
                else
                    window.close();
                return GLib.SOURCE_REMOVE;
            }
        } else if (phase === 'installing' && title === 'Atualização em andamento') {
            requireLayout(find(Gtk.ProgressBar) && !find(Gtk.Button, 'Atualizar'), 'Progresso ou bloqueio ausente');
            print(`Instalação: ${size}`);
            phase = 'result';
        } else if (phase === 'result' && title !== 'Atualização em andamento') {
            requireLayout(title === (scenario === 'error' ? 'Falha na atualização' : 'Atualização concluída'), title);
            requireLayout(!find(Gtk.Button, 'Agora não'), 'Oferta anterior ainda visível');
            if (scenario === 'error') {
                const details = find(Gtk.ScrolledWindow).get_child().get_child();
                requireLayout(details.label.includes('SHA-256'), 'Detalhe real do backend ausente');
                visibleBounds(details);
            } else {
                requireLayout(items.some(w => w instanceof Gtk.Label && w.label.includes('1.3.0')
                    && w.label.includes('novamente na sessão')), 'Informação de sucesso incompleta');
            }
            print(`${title}: ${size}`);
            button('Fechar').emit('clicked');
            return GLib.SOURCE_REMOVE;
        }
        return GLib.SOURCE_CONTINUE;
    } catch (error) {
        logError(error);
        System.exit(1);
    }
});
