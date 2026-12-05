#!/usr/bin/env python3
"""Manual, fail-closed updater for official Quota Panel GitHub Releases."""
import argparse
from contextlib import contextmanager
import ctypes
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

API = 'https://api.github.com/repos/kassio8/quota-panel-gnome/releases?per_page=100&page={}'
UUID = 'codex-quota@kassio8'
ASSETS = {'legacy': 'quota-panel-legacy.shell-extension.zip', 'modern': 'quota-panel-modern.shell-extension.zip'}
MAX_API = 2 * 1024 * 1024
MAX_ZIP = 64 * 1024 * 1024
MAX_UNPACKED = 128 * 1024 * 1024
MAX_ENTRIES = 10000
MAX_NOTE_BYTES = 40000
TIMEOUT = 15
MAX_RELEASE_PAGES = 5
SEMVER = re.compile(r'^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$')


def parse_version(value):
    match = SEMVER.fullmatch(value or '')
    if not match:
        return None
    major, minor, patch, pre, build = match.group(1, 2, 3, 4, 5)
    if pre:
        identifiers = pre.split('.')
        if any(not part or (part.isdigit() and len(part) > 1 and part.startswith('0')) for part in identifiers):
            return None
    if build and any(not part for part in build.split('.')):
        return None
    prerelease = None if pre is None else tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split('.'))
    return int(major), int(minor), int(patch), prerelease


def compare_versions(left, right):
    a, b = parse_version(left), parse_version(right)
    if a is None or b is None:
        raise ValueError('Versão SemVer inválida')
    if a[:3] != b[:3]:
        return (a[:3] > b[:3]) - (a[:3] < b[:3])
    if a[3] is None or b[3] is None:
        return 0 if a[3] is b[3] else (1 if a[3] is None else -1)
    return (a[3] > b[3]) - (a[3] < b[3])


def fetch(url, limit=MAX_API):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname not in {'api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}:
        raise ValueError('Origem HTTPS não permitida')
    class RedirectGuard(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, response, code, message, headers, new_url):
            target = urllib.parse.urlparse(new_url)
            if target.scheme != 'https' or target.hostname not in {'api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}:
                raise ValueError('Redirecionamento para origem não permitida')
            return super().redirect_request(request, response, code, message, headers, new_url)
    opener = urllib.request.build_opener(RedirectGuard())
    accept = 'application/octet-stream' if '/releases/assets/' in parsed.path else 'application/vnd.github+json'
    request = urllib.request.Request(url, headers={'Accept': accept, 'User-Agent': 'Quota-Panel-Updater'})
    deadline = time.monotonic() + (30 if limit > MAX_API else TIMEOUT)
    with opener.open(request, timeout=TIMEOUT) as response:
        final = urllib.parse.urlparse(response.geturl())
        if final.scheme != 'https' or final.hostname not in {'api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}:
            raise ValueError('Redirecionamento para origem não permitida')
        parts = []
        size = 0
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError('Tempo limite de transferência excedido')
            chunk = response.read(min(65536, limit + 1 - size))
            if not chunk:
                break
            parts.append(chunk)
            size += len(chunk)
            if size > limit:
                break
        data = b''.join(parts)
    if len(data) > limit:
        raise ValueError('Resposta excede o limite permitido')
    return data


def get_releases():
    result = []
    deadline = time.monotonic() + 45
    for page in range(1, MAX_RELEASE_PAGES + 1):
        if time.monotonic() > deadline:
            return result, False
        try:
            data = json.loads(fetch(API.format(page)))
        except Exception:
            if result:
                return result, False
            raise
        if not isinstance(data, list):
            raise ValueError('Resposta inválida da API')
        result.extend(item for item in data if isinstance(item, dict))
        if len(data) < 100:
            return result, True
    return result, False


def shell_major():
    result = subprocess.run(['gnome-shell', '--version'], capture_output=True, text=True, timeout=5, check=True)
    match = re.search(r'GNOME Shell\s+(\d+)', result.stdout + result.stderr)
    if not match:
        raise ValueError('Não foi possível identificar a versão do GNOME Shell')
    return int(match.group(1))


def family_for(major):
    if 42 <= major <= 44:
        return 'legacy'
    if 45 <= major <= 51:
        return 'modern'
    return None


def select_release(releases, family, installed=None):
    eligible = []
    incomplete = False
    for rel in releases:
        tag = rel.get('tag_name')
        if not isinstance(tag, str):
            continue
        version = tag.removeprefix('v')
        parsed = parse_version(version)
        if rel.get('draft') or rel.get('prerelease') or parsed is None or parsed[3] is not None:
            continue
        assets = rel.get('assets') if isinstance(rel.get('assets'), list) else []
        asset = next((a for a in assets if isinstance(a, dict) and a.get('name') == ASSETS[family]
                      and a.get('state', 'uploaded') == 'uploaded'), None)
        if asset is None:
            incomplete = True
            continue
        try:
            if installed and compare_versions(version, installed) <= 0:
                continue
        except ValueError:
            installed = None
        eligible.append((version, rel, asset))
    eligible.sort(key=lambda row: parse_version(row[0]), reverse=True)
    if not eligible:
        return None, incomplete
    return eligible[0], incomplete


def bounded_body(value):
    if not isinstance(value, str):
        return '', False
    encoded = value.encode('utf-8')
    if len(encoded) <= MAX_NOTE_BYTES:
        return value, False
    return encoded[:MAX_NOTE_BYTES].decode('utf-8', 'ignore'), True


def release_details(rel, family, shell):
    tag = rel.get('tag_name')
    if not isinstance(tag, str):
        return None
    version = tag.removeprefix('v')
    assets = rel.get('assets') if isinstance(rel.get('assets'), list) else []
    asset = next((a for a in assets if isinstance(a, dict) and a.get('name') == ASSETS[family]
                  and a.get('state', 'uploaded') == 'uploaded'), None)
    if not asset:
        return None
    manifest = next((a for a in assets if isinstance(a, dict) and a.get('name') == 'SHA256SUMS'), None)
    body, _truncated = bounded_body(rel.get('body'))
    return {'version': version, 'url': rel.get('html_url', ''), 'body': body,
            'asset_url': asset.get('url'), 'asset_name': asset.get('name'), 'digest': asset.get('digest'),
            'manifest_url': manifest.get('url') if manifest else None,
            'manifest_digest': manifest.get('digest') if manifest else None,
            'family': family, 'shell': shell, 'tag': rel.get('tag_name')}


def metadata_from_zip(path, family, shell):
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError('ZIP excede o limite de arquivos')
        total = sum(i.file_size for i in infos)
        if total > MAX_UNPACKED:
            raise ValueError('Conteúdo descompactado excede o limite')
        names = set()
        for info in infos:
            name = info.filename
            pure = PurePosixPath(name)
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            normalized = name.rstrip('/') if info.is_dir() else name
            if (pure.is_absolute() or '..' in pure.parts or '\\' in name or stat.S_ISLNK(mode)
                    or file_type not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or mode & (stat.S_ISUID | stat.S_ISGID)
                    or pure.as_posix() != normalized or not pure.parts):
                raise ValueError('ZIP contém caminho ou link perigoso')
            if name in names:
                raise ValueError('ZIP contém entradas duplicadas')
            names.add(name)
        required = {'metadata.json', 'extension.js', 'updater.py', 'updater-ui.js',
                    'quota-panel-color.svg', 'schemas/gschemas.compiled'}
        if not required.issubset(names):
            raise ValueError('ZIP não tem a estrutura de uma extensão GNOME')
        metadata = json.loads(archive.read('metadata.json'))
        if metadata.get('uuid') != UUID:
            raise ValueError('UUID do pacote não corresponde ao Quota Panel')
        version = metadata.get('distribution-version')
        shell_versions = metadata.get('shell-version')
        if not isinstance(version, str) or not parse_version(version):
            raise ValueError('Pacote sem versão semântica válida')
        if not isinstance(shell_versions, list) or str(shell) not in shell_versions:
            raise ValueError('Pacote não declara compatibilidade com esta versão do GNOME')
        if family == 'legacy' and shell > 44 or family == 'modern' and shell < 45:
            raise ValueError('Família do pacote incompatível')
        schema = metadata.get('settings-schema')
        if not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z0-9.-]+', schema) or f'schemas/{schema}.gschema.xml' not in names:
            raise ValueError('Pacote sem o esquema GSettings declarado')
        if not archive.read('schemas/gschemas.compiled'):
            raise ValueError('Esquema GSettings compilado ausente ou vazio')
        return version


def verify_installed_directory(target, expected_version, family, shell):
    required = ('extension.js', 'metadata.json', 'updater.py', 'updater-ui.js',
                'quota-panel-color.svg', 'schemas/gschemas.compiled')
    for name in required:
        path = Path(target) / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f'Arquivo necessário ausente após instalar: {name}')
    metadata = json.loads((Path(target) / 'metadata.json').read_text())
    if metadata.get('uuid') != UUID or metadata.get('distribution-version') != expected_version:
        raise ValueError('Metadados instalados não correspondem à versão validada')
    shell_versions = metadata.get('shell-version')
    if not isinstance(shell_versions, list) or str(shell) not in shell_versions:
        raise ValueError('Compatibilidade GNOME não foi preservada no pacote instalado')
    if family_for(shell) != family:
        raise ValueError('A família do pacote instalado não corresponde ao GNOME')


def check(installed_path):
    lock_path = Path(installed_path).parent / '.codex-quota-update.lock'
    if lock_path.exists():
        try:
            with lock_path.open('r+') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lock, fcntl.LOCK_UN)
        except BlockingIOError:
            return {'status': 'busy', 'message': 'Já existe uma operação de atualização em andamento.'}
    shell = shell_major()
    family = family_for(shell)
    if not family:
        return {'status': 'unsupported', 'message': f'GNOME {shell} fora das versões alvo validadas.'}
    installed = None
    try:
        metadata = json.loads((Path(installed_path) / 'metadata.json').read_text())
        candidate = metadata.get('distribution-version')
        if isinstance(candidate, str) and parse_version(candidate):
            installed = candidate
    except (OSError, ValueError, TypeError):
        pass
    releases, complete = get_releases()
    selected, _missing_asset = select_release(releases, family, installed)
    if selected is None:
        return {'status': 'none', 'message': 'Não há uma Release estável compatível mais recente.',
                'installed': installed}
    version, rel, _ = selected
    try:
        accumulated = []
        if installed is None:
            body, body_truncated = bounded_body(rel.get('body'))
            accumulated = [{'version': version, 'body': body}]
            notes_incomplete = body_truncated
        else:
            seen = set()
            notes_incomplete = False
            for release in releases:
                tag = release.get('tag_name')
                if not isinstance(tag, str):
                    continue
                tag_version = tag.removeprefix('v')
                if release.get('draft') or release.get('prerelease') or parse_version(tag_version) is None or parse_version(tag_version)[3] is not None:
                    continue
                if compare_versions(installed, tag_version) < 0 and compare_versions(tag_version, version) <= 0:
                    key = parse_version(tag_version)
                    if key not in seen:
                        seen.add(key)
                        body, body_truncated = bounded_body(release.get('body'))
                        notes_incomplete = notes_incomplete or body_truncated
                        accumulated.append({'version': tag_version, 'body': body})
            accumulated.sort(key=lambda row: parse_version(row['version']), reverse=True)
        notes_incomplete = notes_incomplete or len(accumulated) > 30 or not complete
        accumulated = accumulated[:30]
        notes_size = 0
        for item in accumulated:
            notes_size += len(item['body'].encode('utf-8'))
            if notes_size > 100 * 1024:
                notes_incomplete = True
                accumulated = accumulated[:max(1, accumulated.index(item))]
                break
    except (ValueError, TypeError):
        body, _body_truncated = bounded_body(rel.get('body'))
        accumulated = [{'version': version, 'body': body}]
        notes_incomplete = True
    selected_details = release_details(rel, family, shell)
    # The API tag and package's embedded version must agree before it is offered.
    return {'status': 'available', 'installed': installed, 'unknown_installed': installed is None,
            **selected_details,
            'notes': accumulated,
            'incomplete': notes_incomplete, 'tag': rel.get('tag_name')}


def verify_digest(data, expected):
    if not isinstance(expected, str) or not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', expected):
        raise ValueError('A Release não fornece digest SHA-256 oficial verificável')
    actual = hashlib.sha256(data).hexdigest()
    if actual.lower() != expected.split(':', 1)[1].lower():
        raise ValueError('SHA-256 do pacote não corresponde ao digest da Release')
    return actual


def manifest_digest(data, filename, expected_digest=None):
    if expected_digest:
        verify_digest(data, expected_digest)
    try:
        text = data.decode('ascii')
    except UnicodeDecodeError as error:
        raise ValueError('Manifesto SHA256SUMS inválido') from error
    matches = []
    for line in text.splitlines():
        match = re.fullmatch(r'([0-9a-fA-F]{64})  ([A-Za-z0-9._-]+)', line)
        if match and match.group(2) == filename:
            matches.append(match.group(1).lower())
    if len(matches) != 1:
        raise ValueError('Manifesto não contém exatamente um checksum do pacote')
    return matches[0]


@contextmanager
def update_lock(target):
    path = Path(target).parent / '.codex-quota-update.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Já existe uma operação de atualização em andamento.') from error
        yield


def rename_directory(left, right, flags):
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError as error:
        raise OSError(errno.ENOSYS, 'renameat2 indisponível neste sistema') from error
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p,
                          ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    at_fdcwd = -100
    if renameat2(at_fdcwd, os.fsencode(left), at_fdcwd, os.fsencode(right), flags) != 0:
        code = ctypes.get_errno()
        raise OSError(code, f'Troca atômica indisponível ou malsucedida: {os.strerror(code)}')


def exchange_directories(left, right):
    rename_directory(left, right, 2)  # Linux RENAME_EXCHANGE


def sync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def is_project_backup(backup):
    try:
        directory = os.open(backup, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open('metadata.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory)
            with os.fdopen(fd, 'rb') as metadata:
                if not stat.S_ISREG(os.fstat(metadata.fileno()).st_mode):
                    return False
                return json.load(metadata).get('uuid') == UUID
        finally:
            os.close(directory)
    except (OSError, ValueError, AttributeError):
        return False


def check_backup_conflicts(target, current_recovery=None):
    for entry in target.parent.iterdir():
        if entry != current_recovery and entry.name.startswith('.quota-panel-recovery-'):
            raise ValueError(f'Recuperação pendente em {entry}. Resolva-a manualmente antes de atualizar.')
    backup = target.with_name(target.name + '.quota-panel-backup')
    try:
        backup.lstat()
    except FileNotFoundError:
        return backup
    except OSError:
        pass
    if not is_project_backup(backup):
        raise ValueError(f'Conflito no destino do backup {backup}. Verifique o conteúdo e libere o caminho manualmente antes de atualizar.')
    return backup


def replace_installation(stage, target, expected, metadata):
    # This directory is deliberately outside TemporaryDirectory cleanup: after
    # the exchange it contains the old installation, even if the process dies.
    recovery = Path(tempfile.mkdtemp(prefix='.quota-panel-recovery-', dir=target.parent))
    staged = recovery / 'previous'
    prepared = stage.stat()
    try:
        stage.rename(staged)
        for directory, _, files in os.walk(staged, topdown=False):
            for name in files:
                sync_path(Path(directory) / name)
            sync_path(directory)
        sync_path(recovery)
        sync_path(target.parent)
        if prepared.st_dev != expected.st_dev:
            raise OSError(errno.EXDEV, 'A troca exige o mesmo sistema de arquivos')
        try:
            current = target.lstat()
            same_metadata = (target / 'metadata.json').read_bytes() == metadata
        except FileNotFoundError:
            raise ValueError('A instalação foi removida ou alterada durante a atualização') from None
        if (current.st_dev, current.st_ino, current.st_ctime_ns) != (
            expected.st_dev, expected.st_ino, expected.st_ctime_ns
        ) or not same_metadata:
            raise ValueError('A instalação foi removida ou alterada durante a atualização')
        backup = check_backup_conflicts(target, recovery)
        exchange_directories(staged, target)
    finally:
        # Only discard the prepared package if it still has its original inode.
        if not staged.exists():
            recovery.rmdir()
        elif os.path.samestat(staged.lstat(), prepared):
            shutil.rmtree(recovery)

    sync_path(recovery)
    sync_path(target.parent)
    try:
        rename_directory(staged, backup, 1)  # Linux RENAME_NOREPLACE
    except FileExistsError:
        if not is_project_backup(backup):
            return
        exchange_directories(staged, backup)
        sync_path(recovery)
        sync_path(target.parent)
        shutil.rmtree(staged)
    recovery.rmdir()
    sync_path(target.parent)


def install_locked(info, installed_path):
    if info.get('family') not in ASSETS or info.get('asset_name') != ASSETS[info.get('family')]:
        raise ValueError('Asset não reconhecido')

    def is_release_asset_url(value):
        parsed = urllib.parse.urlparse(value or '')
        return (parsed.scheme == 'https' and parsed.hostname == 'api.github.com'
                and re.fullmatch(r'/repos/kassio8/quota-panel-gnome/releases/assets/\d+', parsed.path)
                and not parsed.query and not parsed.username)

    if not is_release_asset_url(info.get('asset_url')):
        raise ValueError('Asset fora da origem oficial')
    target = Path(installed_path)
    try:
        expected = target.lstat()
        if not stat.S_ISDIR(expected.st_mode):
            raise ValueError('O caminho da extensão não é um diretório de instalação')
        metadata = (target / 'metadata.json').read_bytes()
    except FileNotFoundError:
        raise ValueError('A instalação foi removida ou alterada durante a atualização') from None
    current_metadata = json.loads(metadata)
    if current_metadata.get('uuid') != UUID:
        raise ValueError('O diretório instalado não pertence ao Quota Panel')
    check_backup_conflicts(target)
    current_version = current_metadata.get('distribution-version')
    if isinstance(current_version, str) and parse_version(current_version) and compare_versions(info['version'], current_version) <= 0:
        raise ValueError('A instalação atual já está nesta versão ou em uma versão superior; não será feito downgrade.')
    data = fetch(info['asset_url'], MAX_ZIP)
    digest = info.get('digest')
    from_manifest = None
    if info.get('manifest_url'):
        if not is_release_asset_url(info['manifest_url']):
            raise ValueError('Manifesto fora da origem oficial')
        manifest = fetch(info['manifest_url'], 1024 * 1024)
        from_manifest = manifest_digest(manifest, info['asset_name'], info.get('manifest_digest'))
    actual = hashlib.sha256(data).hexdigest()
    if digest:
        verify_digest(data, digest)
        if from_manifest and from_manifest != actual:
            raise ValueError('Digest da Release diverge do manifesto SHA256SUMS')
    elif from_manifest:
        if actual != from_manifest:
            raise ValueError('SHA-256 do pacote não corresponde ao manifesto')
    else:
        raise ValueError('Não há digest nem manifesto SHA-256 verificável nesta Release')
    with tempfile.TemporaryDirectory(prefix='.quota-panel-update-', dir=target.parent) as temp:
        zip_path = Path(temp) / 'package.zip'
        zip_path.write_bytes(data)
        version = metadata_from_zip(zip_path, info['family'], int(info['shell']))
        if version != info['version']:
            raise ValueError('Versão do pacote diverge da tag da Release')
        stage = Path(temp) / 'staged'
        stage.mkdir()
        with zipfile.ZipFile(zip_path) as archive:
            for info_entry in archive.infolist():
                relative = PurePosixPath(info_entry.filename)
                destination = stage.joinpath(*relative.parts)
                if info_entry.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info_entry) as source, destination.open('wb') as output:
                    shutil.copyfileobj(source, output)
                destination.chmod(0o644)
        # Preserve user-specific CLI configuration that is intentionally outside Release archives.
        try:
            shutil.copy2(target / 'codex-path.txt', stage / 'codex-path.txt')
        except FileNotFoundError:
            pass
        verify_installed_directory(stage, version, info['family'], int(info['shell']))
        replace_installation(stage, target, expected, metadata)
    return version


def install(info, installed_path):
    with update_lock(installed_path):
        return install_locked(info, installed_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=['check', 'install'])
    parser.add_argument('--target', required=True)
    parser.add_argument('--info')
    args = parser.parse_args()
    try:
        if args.operation == 'check':
            result = check(args.target)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        version = install(json.loads(Path(args.info).read_text()), args.target)
        print(json.dumps({'status': 'installed', 'version': version}, ensure_ascii=False))
        return 0
    except Exception as error:
        print(json.dumps({'status': 'error', 'message': str(error)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
