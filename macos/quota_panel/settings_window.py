# SPDX-License-Identifier: GPL-2.0-or-later
"""Native macOS settings window, kept separate from quota querying."""

from __future__ import annotations

from dataclasses import dataclass

from .config import (
    ConfigError,
    DEFAULT_INTERVAL_SECONDS,
    parse_settings,
    read_config_snapshot,
    save_settings,
    validate_settings,
)


@dataclass
class SettingsDraft:
    """Editable values that stay separate from persisted user preferences."""

    interval_text: str
    codex_path: str

    @classmethod
    def from_settings(cls, settings):
        return cls(str(settings.interval_seconds), settings.codex_path)

    def restore_defaults(self):
        self.interval_text = str(DEFAULT_INTERVAL_SECONDS)
        self.codex_path = ""

    def validated_settings(self):
        value = self.interval_text.strip()
        if not value or any(character not in "0123456789" for character in value):
            raise ConfigError("Informe o intervalo como um número inteiro de segundos.")
        return validate_settings(int(value), self.codex_path)


class SettingsWindowManager:
    """Keep one settings window alive and reuse it until it is closed."""

    def __init__(self, factory):
        self._factory = factory
        self._window = None

    @property
    def window(self):
        return self._window

    def show(self):
        if self._window is None:
            self._window = self._factory(self._did_close)
        self._window.show()
        return self._window

    def _did_close(self):
        self._window = None

    def close(self):
        window = self._window
        if window is not None:
            window.close()


try:
    import AppKit
    import Foundation
except ImportError:  # The pure configuration code remains importable on Linux.
    AppKit = None
    Foundation = None


if AppKit is not None:
    class _WindowActions(Foundation.NSObject):
        def initWithController_(self, controller):
            self = super().init()
            if self is None:
                return None
            self.controller = controller
            return self

        def save_(self, _sender):
            self.controller.save()

        def cancel_(self, _sender):
            self.controller.close()

        def restoreDefaults_(self, _sender):
            self.controller.restore_defaults()


    class _WindowDelegate(Foundation.NSObject):
        def initWithController_(self, controller):
            self = super().init()
            if self is None:
                return None
            self.controller = controller
            return self

        def windowWillClose_(self, _notification):
            self.controller._did_close()


    class SettingsWindowController:
        def __init__(self, store, on_saved, on_close):
            self._store = store
            self._on_saved = on_saved
            self._on_close = on_close
            self._closed = False
            snapshot = read_config_snapshot(store.path)
            self._revision = snapshot.revision
            self._draft = SettingsDraft.from_settings(parse_settings(snapshot.data))
            self._window = self._make_window()
            self._actions = _WindowActions.alloc().initWithController_(self)
            self._delegate = _WindowDelegate.alloc().initWithController_(self)
            self._window.setDelegate_(self._delegate)
            self._interval_field = self._make_field(
                AppKit.NSMakeRect(360, 170, 140, 28), self._draft.interval_text
            )
            self._path_field = self._make_field(
                AppKit.NSMakeRect(20, 78, 480, 28), self._draft.codex_path
            )
            self._path_field.setPlaceholderString_("Detecção automática")
            self._add_form()

        @staticmethod
        def _label(text, frame):
            label = AppKit.NSTextField.alloc().initWithFrame_(frame)
            label.setStringValue_(text)
            label.setEditable_(False)
            label.setSelectable_(False)
            label.setBezeled_(False)
            label.setDrawsBackground_(False)
            return label

        @staticmethod
        def _make_field(frame, value):
            field = AppKit.NSTextField.alloc().initWithFrame_(frame)
            field.setStringValue_(value)
            field.setEditable_(True)
            field.setSelectable_(True)
            field.setBezeled_(True)
            return field

        @staticmethod
        def _button(title, frame, target, action):
            button = AppKit.NSButton.alloc().initWithFrame_(frame)
            button.setTitle_(title)
            button.setTarget_(target)
            button.setAction_(action)
            button.setBezelStyle_(AppKit.NSBezelStyleRounded)
            return button

        def _make_window(self):
            rect = AppKit.NSMakeRect(0, 0, 520, 285)
            style = (
                AppKit.NSWindowStyleMaskTitled
                | AppKit.NSWindowStyleMaskClosable
                | AppKit.NSWindowStyleMaskMiniaturizable
            )
            window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                rect, style, AppKit.NSBackingStoreBuffered, False
            )
            window.setTitle_("Configurações do Quota Panel")
            window.setReleasedWhenClosed_(False)
            window.center()
            return window

        def _add_form(self):
            view = self._window.contentView()
            view.addSubview_(self._label(
                "As alterações são aplicadas após salvar.", AppKit.NSMakeRect(20, 230, 480, 22)
            ))
            view.addSubview_(self._label(
                "Intervalo de atualização (segundos)", AppKit.NSMakeRect(20, 173, 320, 22)
            ))
            view.addSubview_(self._interval_field)
            view.addSubview_(self._label(
                "Use um valor entre 30 e 900 segundos.", AppKit.NSMakeRect(20, 148, 480, 18)
            ))
            view.addSubview_(self._label(
                "Caminho do Codex CLI", AppKit.NSMakeRect(20, 112, 480, 22)
            ))
            view.addSubview_(self._path_field)
            view.addSubview_(self._label(
                "Deixe vazio para detectar automaticamente. Informe um caminho absoluto para personalizar.",
                AppKit.NSMakeRect(20, 53, 480, 18),
            ))
            view.addSubview_(self._button(
                "Restaurar padrões", AppKit.NSMakeRect(20, 14, 140, 32),
                self._actions, "restoreDefaults:",
            ))
            view.addSubview_(self._button(
                "Cancelar", AppKit.NSMakeRect(315, 14, 85, 32), self._actions, "cancel:"
            ))
            view.addSubview_(self._button(
                "Salvar", AppKit.NSMakeRect(410, 14, 90, 32), self._actions, "save:"
            ))

        def show(self):
            self._closed = False
            AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            self._window.makeKeyAndOrderFront_(None)

        def restore_defaults(self):
            self._draft.restore_defaults()
            self._interval_field.setStringValue_(str(DEFAULT_INTERVAL_SECONDS))
            self._path_field.setStringValue_("")

        def save(self):
            raw_interval = self._interval_field.stringValue().strip()
            try:
                self._draft.interval_text = raw_interval
                self._draft.codex_path = self._path_field.stringValue()
                settings = self._draft.validated_settings()
                save_settings(settings, self._store.path, expected_revision=self._revision)
            except ConfigError as error:
                show_configuration_error(str(error))
                return
            self._on_saved()
            self.close()

        def close(self):
            self._window.close()

        def _did_close(self):
            if not self._closed:
                self._closed = True
                self._on_close()


    def show_configuration_error(message, title="Não foi possível abrir as configurações"):
        alert = AppKit.NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(message)
        alert.addButtonWithTitle_("OK")
        alert.runModal()

else:
    class SettingsWindowController:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError("AppKit/PyObjC está disponível somente no macOS")


    def show_configuration_error(message, title="Não foi possível abrir as configurações"):
        raise RuntimeError(message)
