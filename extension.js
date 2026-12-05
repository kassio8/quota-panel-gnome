import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {resetLabel, summaryLabel, windowLabel} from './presentation.js';
import {watchAppearance} from './appearance.js';
import {watchRefreshInterval} from './refresh.js';

const PROCESS_TIMEOUT_SECONDS = 20;
const UPDATE_LAUNCHER = 'org.kassio8.QuotaPanel.Updater.desktop';

function isLegacyQuotaPanelLauncher(text) {
    return text.includes('Name=Atualizar Quota Panel')
        && /^Exec=\/bin\/sh\s+".*install-gui\.sh"$/m.test(text)
        && /^Icon=.*quota-panel-color\.svg$/m.test(text);
}

export default class CodexQuotaExtension extends Extension {
    enable() {
        try {
            this._ensureUpdateLauncher();
        } catch (error) {
            console.warn(`Quota Panel: o atalho do atualizador não pôde ser criado: ${error}`);
        }
        this._generation = (this._generation ?? 0) + 1;
        this._indicator = new PanelMenu.Button(0.0, this.metadata.name, false);
        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        this._icon = new St.Icon({
            style_class: 'system-status-icon',
            accessible_name: 'Quota Panel',
        });
        box.add_child(this._icon);
        this._settings = this.getSettings();
        this._stopAppearance = watchAppearance(this._settings, appearance => {
            this._icon.gicon = new Gio.FileIcon({file: this.dir.get_child(appearance.file)});
            this._icon.style = `icon-size: ${appearance.size}px; -st-icon-style: ${appearance.style};`;
        });
        this._label = new St.Label({
            text: '…',
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(this._label);
        this._indicator.add_child(box);
        Main.panel.addToStatusArea(this.uuid, this._indicator);

        this._render({status: 'unavailable', message: 'Consultando cota…', buckets: []});
        this._refresh();
        this._stopRefresh = watchRefreshInterval(this._settings, () => this._refresh());
    }

    disable() {
        try {
            this._removeUpdateLauncher();
        } catch (error) {
            console.warn(`Quota Panel: o atalho do atualizador não pôde ser removido: ${error}`);
        }
        this._generation++;
        this._stopAppearance?.();
        this._stopAppearance = null;
        this._stopRefresh?.();
        this._stopRefresh = null;
        this._settings = null;
        if (this._watchdogId) {
            GLib.Source.remove(this._watchdogId);
            this._watchdogId = 0;
        }
        if (this._process) {
            this._process.send_signal(15);
            this._process = null;
        }
        this._indicator?.destroy();
        this._indicator = null;
        this._icon = null;
        this._label = null;
        this._busy = false;
    }

    _ensureUpdateLauncher() {
        const dataHome = GLib.get_user_data_dir();
        const supportDir = GLib.build_filenamev([dataHome, 'quota-panel-updater']);
        const applications = GLib.build_filenamev([dataHome, 'applications']);
        GLib.mkdir_with_parents(supportDir, 0o755);
        GLib.mkdir_with_parents(applications, 0o755);
        for (const name of ['updater.py', 'updater-ui.js', 'quota-panel-color.svg']) {
            const [, bytes] = Gio.File.new_for_path(GLib.build_filenamev([this.path, name])).load_contents(null);
            Gio.File.new_for_path(GLib.build_filenamev([supportDir, name]))
                .replace_contents(bytes, null, false, Gio.FileCreateFlags.REPLACE_DESTINATION, null);
        }
        const quote = value => `"${value.replace(/[%\\"]/g, char => char === '%' ? '%%' : `\\${char}`)}"`;
        const legacy = Gio.File.new_for_path(GLib.build_filenamev([applications, 'codex-quota-update.desktop']));
        if (legacy.query_exists(null)) {
            try {
                const [, contents] = legacy.load_contents(null);
                const oldText = new TextDecoder().decode(contents);
                if (isLegacyQuotaPanelLauncher(oldText))
                    legacy.delete(null);
            } catch (error) {
                console.warn(`Quota Panel: não foi possível migrar o atalho anterior: ${error}`);
            }
        }
        const desktopPath = GLib.build_filenamev([applications, UPDATE_LAUNCHER]);
        const desktopFile = Gio.File.new_for_path(desktopPath);
        if (desktopFile.query_exists(null)) {
            try {
                const [, contents] = desktopFile.load_contents(null);
                if (!new TextDecoder().decode(contents).includes('X-QuotaPanel-Owned=true'))
                    return; // Never replace another application's desktop entry.
            } catch (_error) {
                return;
            }
        }
        const launcher = `[Desktop Entry]\nType=Application\nName=Atualizar Quota Panel\nComment=Verifica Releases oficiais do Quota Panel\nExec=gjs -m ${quote(GLib.build_filenamev([supportDir, 'updater-ui.js']))}\nTryExec=gjs\nIcon=${GLib.build_filenamev([supportDir, 'quota-panel-color.svg'])}\nTerminal=false\nCategories=Utility;\nStartupNotify=false\nX-QuotaPanel-Owned=true\n`;
        desktopFile.replace_contents(launcher, null, false,
            Gio.FileCreateFlags.REPLACE_DESTINATION, null);

    }

    _removeUpdateLauncher() {
        const applications = GLib.build_filenamev([GLib.get_user_data_dir(), 'applications']);
        const file = Gio.File.new_for_path(GLib.build_filenamev([applications, UPDATE_LAUNCHER]));
        if (file.query_exists(null)) {
            try {
                const [, contents] = file.load_contents(null);
                if (new TextDecoder().decode(contents).includes('X-QuotaPanel-Owned=true'))
                    file.delete(null);
            } catch (error) {
                console.warn(`Quota Panel: não foi possível remover o atalho: ${error}`);
            }
        }
        const legacy = Gio.File.new_for_path(GLib.build_filenamev([applications, 'codex-quota-update.desktop']));
        try {
            if (legacy.query_exists(null)) {
                const [, contents] = legacy.load_contents(null);
                const text = new TextDecoder().decode(contents);
                if (isLegacyQuotaPanelLauncher(text))
                    legacy.delete(null);
            }
        } catch (error) {
            console.warn(`Quota Panel: não foi possível remover o atalho antigo: ${error}`);
        }
    }

    async _refresh() {
        if (this._busy || !this._indicator)
            return;
        this._busy = true;
        const generation = this._generation;
        let timedOut = false;

        try {
            const process = Gio.Subprocess.new(
                ['gjs', '-m', GLib.build_filenamev([this.path, 'reader.js']),
                    this._settings.get_string('codex-path')],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
            );
            this._process = process;
            this._watchdogId = GLib.timeout_add_seconds(
                GLib.PRIORITY_DEFAULT, PROCESS_TIMEOUT_SECONDS, () => {
                    this._watchdogId = 0;
                    timedOut = true;
                    process.send_signal(15);
                    return GLib.SOURCE_REMOVE;
                }
            );

            const stdout = await new Promise((resolve, reject) => {
                process.communicate_utf8_async(null, null, (source, result) => {
                    try {
                        const [, output] = source.communicate_utf8_finish(result);
                        resolve(output);
                    } catch (error) {
                        reject(error);
                    }
                });
            });
            if (generation !== this._generation)
                return;
            if (timedOut)
                throw new Error('Tempo esgotado ao consultar o Codex');
            const quota = JSON.parse(stdout);
            if (!['ok', 'unavailable', 'error'].includes(quota.status))
                throw new Error('Resposta inválida do leitor');
            this._render(quota);
        } catch (error) {
            if (generation === this._generation) {
                const message = timedOut
                    ? 'Tempo esgotado ao consultar o Codex'
                    : 'Não foi possível consultar a cota';
                this._render({status: 'error', message, buckets: []});
                console.warn(`Quota Panel: ${error}`);
            }
        } finally {
            if (generation === this._generation) {
                if (this._watchdogId) {
                    GLib.Source.remove(this._watchdogId);
                    this._watchdogId = 0;
                }
                this._process = null;
                this._busy = false;
            }
        }
    }

    _addRow(text) {
        this._indicator.menu.addMenuItem(new PopupMenu.PopupMenuItem(text, {
            reactive: false,
            can_focus: false,
        }));
    }

    _render(quota) {
        if (!this._indicator)
            return;
        this._label.text = summaryLabel(quota);
        const menu = this._indicator.menu;
        menu.removeAll();

        if (quota.status === 'error') {
            this._addRow(quota.message ?? 'Cota indisponível');
        } else {
            if (quota.ordinaryUsageAllowed === false)
                this._addRow('Uso incluído indisponível nesta conta');
            if (quota.status === 'unavailable')
                this._addRow(quota.message ?? 'Cota indisponível');

            for (const bucket of quota.buckets ?? []) {
                if (!Array.isArray(bucket.windows) || !bucket.windows.length)
                    continue;
                menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem(bucket.name));
                for (const window of bucket.windows) {
                    this._addRow(windowLabel(window));
                    this._addRow(resetLabel(window.resetsAt));
                }
            }
            if (Number.isInteger(quota.checkedAt)) {
                const time = new Date(quota.checkedAt * 1000)
                    .toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'});
                menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
                this._addRow(`Atualizado às ${time}`);
            }
        }

        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addAction('Atualizar agora', () => this._refresh());
        menu.addAction('Configurações…', () => this.openPreferences());
    }
}
