#!/usr/bin/env python3
"""Launch the real updater UI against disposable, local-only release fixtures."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
UUID = 'codex-quota@kassio8'
SCHEMA = 'org.gnome.shell.extensions.codex-quota'
PREFERENCES = {
    'logo-style': '2',
    'icon-size': '24',
    'refresh-interval': '300',
    'codex-path': "'/isolated/preferences/codex'",
}


def main():
    args = sys.argv[1:]
    check_layout = '--check-layout' in args
    if check_layout:
        args.remove('--check-layout')
    if len(args) != 2 or args[0] not in {'three', 'long', 'none', 'error'} \
            or args[1] not in {'update', 'decline', 'close', 'error'} \
            or (args[0] == 'error') != (args[1] == 'error'):
        raise SystemExit(f'Usage: {sys.argv[0]} three|long|none update|decline|close [--check-layout] ou error error [--check-layout]')
    if not shutil.which('gjs') or not shutil.which('glib-compile-schemas'):
        raise SystemExit('Install gjs and libglib2.0-bin before running this harness.')
    shell_result = subprocess.run(['gnome-shell', '--version'], capture_output=True,
                                  text=True, check=True)
    match = re.search(r'GNOME Shell\s+(\d+)', shell_result.stdout + shell_result.stderr)
    if not match:
        raise SystemExit('Could not identify the GNOME Shell version.')
    shell = match.group(1)
    major = int(shell)
    if major < 42 or major > 51:
        raise SystemExit(f'GNOME Shell {major} is outside the updater supported range.')
    family = 'legacy' if major <= 44 else 'modern'
    asset_name = f'quota-panel-{family}.shell-extension.zip'
    scenario, action = args
    root = Path(tempfile.mkdtemp(prefix='quota-panel-updater-gui-'))
    data = root / 'data'
    config = root / 'config'
    install = data / 'gnome-shell' / 'extensions' / UUID
    support = data / 'quota-panel-updater'
    install.mkdir(parents=True)
    support.mkdir(parents=True)
    (install / 'metadata.json').write_text(json.dumps({
        'uuid': UUID, 'distribution-version': '1.0.0', 'shell-version': [shell],
    }))
    (install / 'codex-path.txt').write_text('/isolated/test/codex\n')
    (install / 'old-install.txt').write_text('temporary previous installation\n')
    ui = (ROOT / 'updater-ui.js').read_text()
    ui = ui.replace("application_id: 'org.kassio8.QuotaPanel.Updater'", "flags: Gio.ApplicationFlags.NON_UNIQUE")
    if check_layout:
        probe = (ROOT / 'tests' / 'updater_layout_probe.js').read_text()
        ui = ui.replace('app.run([]);', probe + '\napp.run([]);')
    (support / 'updater-ui.js').write_text(ui)
    shutil.copyfile(ROOT / 'quota-panel-color.svg', support / 'quota-panel-color.svg')

    package_dir = root / 'package'
    package_dir.mkdir()
    subprocess.run([sys.executable, str(ROOT / 'build.py'), '--stage', str(package_dir),
                    '--shell-version', shell, '--version', '1.3.0'], check=True)
    archive_path = root / asset_name
    with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(package_dir.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(package_dir))
    blob = archive_path.read_bytes()
    digest = 'sha256:' + hashlib.sha256(blob).hexdigest()
    asset_url = 'https://api.github.com/repos/kassio8/quota-panel-gnome/releases/assets/9001'

    notes = {
        'three': [
            ('v1.3.0', 'Melhorias na consulta de cotas e correções de acessibilidade.'),
            ('v1.2.0', 'Preferências preservadas durante atualização.'),
            ('v1.1.0', 'Novo atalho para abrir o atualizador.'),
        ],
        'long': [('v1.3.0', '\n'.join(f'- Nota longa {n:03}: texto de rolagem do cenário gráfico.'
                                      for n in range(1, 241)))],
        'error': [('v1.3.0', 'Pacote com digest incorreto para testar a rejeição.')],
        'none': [],
    }[scenario]
    releases = []
    for version, body in notes:
        releases.append({
            'tag_name': version, 'draft': False, 'prerelease': False, 'body': body,
            'html_url': f'https://github.com/kassio8/quota-panel-gnome/releases/tag/{version}',
            'assets': [{'name': asset_name, 'state': 'uploaded', 'digest': 'sha256:' + '0' * 64 if scenario == 'error' else digest,
                        'url': asset_url}],
        })

    fixture = {'releases': releases, 'asset_url': asset_url, 'archive': str(archive_path),
               'real_updater': str(ROOT / 'updater.py')}
    wrapper = support / 'updater.py'
    wrapper.write_text('''import importlib.util, json, time\nfrom pathlib import Path\nfixture = json.loads(Path(__file__).with_name("fixture.json").read_text())\nspec = importlib.util.spec_from_file_location("real_updater", fixture["real_updater"])\nreal = importlib.util.module_from_spec(spec); spec.loader.exec_module(real)\ntime.sleep(0.8)\nreal.get_releases = lambda: (fixture["releases"], True)\ndef local_fetch(url, limit=real.MAX_API):\n    if url == fixture["asset_url"]:\n        data = Path(fixture["archive"]).read_bytes()\n        if len(data) > limit: raise ValueError("Fixture exceeds download limit")\n        return data\n    return real.fetch(url, limit)\nreal.fetch = local_fetch\nreal.main()\n''')
    (support / 'fixture.json').write_text(json.dumps(fixture))

    schemas = data / 'schemas'
    schemas.mkdir(parents=True)
    shutil.copyfile(ROOT / 'schemas' / f'{SCHEMA}.gschema.xml', schemas / f'{SCHEMA}.gschema.xml')
    subprocess.run(['glib-compile-schemas', '--strict', str(schemas)], check=True)
    env = dict(os.environ, XDG_DATA_HOME=str(data), XDG_CONFIG_HOME=str(config),
               GSETTINGS_SCHEMA_DIR=str(schemas), GSETTINGS_BACKEND='keyfile')
    env.update(QUOTA_TEST_SCENARIO=scenario, QUOTA_TEST_ACTION=action)
    for key, value in PREFERENCES.items():
        subprocess.run(['gsettings', 'set', SCHEMA, key, value], env=env, check=True)
    before_preferences = read_preferences(env)
    before_metadata = json.loads((install / 'metadata.json').read_text())
    before_version = before_metadata.get('distribution-version')
    before_codex_path = (install / 'codex-path.txt').read_text()
    personal_data = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')).resolve()
    isolated_install = install.resolve().is_relative_to(data.resolve())
    separate_from_personal = not data.resolve().is_relative_to(personal_data) \
        and not personal_data.is_relative_to(data.resolve())
    print(f'Temporary data: {data}', flush=True)
    print('Close window to end. Temporary tree remains for inspection; remove it with rm -rf only after review.', flush=True)
    ui_result = subprocess.run(['gjs', '-m', str(support / 'updater-ui.js')], env=env, check=False)
    after_metadata = json.loads((install / 'metadata.json').read_text())
    after_version = after_metadata.get('distribution-version')
    after_preferences = read_preferences(env)
    backup = install.with_name(install.name + '.quota-panel-backup')
    backup_metadata = None
    try:
        backup_metadata = json.loads((backup / 'metadata.json').read_text())
    except (OSError, ValueError, TypeError):
        pass
    backup_version = backup_metadata.get('distribution-version') if backup_metadata else None
    backup_valid = bool(backup_metadata and backup_metadata.get('uuid') == UUID
                        and backup_version == before_version
                        and (backup / 'old-install.txt').is_file()
                        and (backup / 'codex-path.txt').read_text() == before_codex_path)
    updated = after_version != before_version
    preferences_preserved = before_preferences == after_preferences
    backup_created = backup.is_dir()
    isolated = isolated_install and separate_from_personal
    unchanged_result = (after_version == before_version and not backup_created
                        and preferences_preserved)
    update_result = (after_version == '1.3.0' and backup_valid and preferences_preserved
                     and (install / 'codex-path.txt').read_text() == before_codex_path)
    action_result = update_result if action == 'update' else unchanged_result
    approved = ui_result.returncode == 0 and isolated and action_result

    print('\nRelatório do teste gráfico')
    print(f'Ação esperada: {action}')
    print(f'Versão anterior: {before_version}')
    print(f'Versão instalada após a operação: {after_version}')
    print(f'Atualização instalada conforme esperado: {"SIM" if updated == (action == "update") else "NÃO"}')
    print(f'Backup criado: {"SIM" if backup_created else "NÃO"}')
    print(f'Versão contida no backup: {backup_version or "não disponível"}')
    print(f'Backup válido: {"SIM" if backup_valid else "NÃO" if backup_created else "N/A (sem atualização)"}')
    for key, label in (('logo-style', 'Tipo de logo'), ('icon-size', 'Tamanho da logo'),
                       ('refresh-interval', 'Intervalo de consulta'), ('codex-path', 'Caminho do Codex')):
        same = before_preferences.get(key) == after_preferences.get(key)
        print(f'{label} preservado: {"SIM" if same else "NÃO"}')
    print(f'Arquivo de caminho do Codex preservado: {"SIM" if (install / "codex-path.txt").read_text() == before_codex_path else "NÃO"}')
    print(f'Instalação pessoal modificada: {"NÃO (isolamento comprovado)" if isolated else "NÃO COMPROVADO"}')
    print(f'Resultado geral: {"APROVADO" if approved else "REPROVADO"}')
    print(f'Dados temporários: {root}')
    return 0 if approved else 1


def read_preferences(env):
    return {key: subprocess.run(['gsettings', 'get', SCHEMA, key], env=env, text=True,
                                capture_output=True, check=True).stdout.strip()
            for key in PREFERENCES}


if __name__ == '__main__':
    sys.exit(main())