"""Offline tests for semver, Release selection, archive validation and recovery."""
import errno
import hashlib
import fcntl
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('quota_updater', ROOT / 'updater.py')
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def release(tag, *, draft=False, prerelease=False, assets=None, body=''):
    return {'tag_name': tag, 'draft': draft, 'prerelease': prerelease,
            'assets': assets or [], 'body': body,
            'html_url': f'https://github.com/kassio8/quota-panel-gnome/releases/tag/{tag}'}


def asset(family='modern', digest=None):
    return {'name': updater.ASSETS[family], 'state': 'uploaded', 'digest': digest,
            'url': 'https://api.github.com/repos/kassio8/quota-panel-gnome/releases/assets/1'}


def zip_bytes(version='1.2.0', shell='46', uuid=updater.UUID):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('metadata.json', json.dumps({'uuid': uuid, 'distribution-version': version,
                                                      'shell-version': [shell],
                                                      'settings-schema': 'org.gnome.test'}))
        archive.writestr('extension.js', 'source')
        archive.writestr('updater.py', 'source')
        archive.writestr('updater-ui.js', 'source')
        archive.writestr('quota-panel-color.svg', '<svg/>')
        archive.writestr('schemas/gschemas.compiled', b'compiled')
        archive.writestr('schemas/org.gnome.test.gschema.xml', '<schema/>')
    return buffer.getvalue()


class UpdaterTests(unittest.TestCase):
    def test_semver_numeric_prerelease_and_reject_invalid(self):
        self.assertGreater(updater.compare_versions('1.10.0', '1.9.0'), 0)
        self.assertLess(updater.compare_versions('1.0.0-rc.2', '1.0.0'), 0)
        self.assertEqual(updater.compare_versions('1.0.0+build.1', '1.0.0'), 0)
        self.assertIsNone(updater.parse_version('01.2.3'))
        self.assertIsNone(updater.parse_version('1.0.0-01'))

    def test_installations_without_known_version_are_not_invented(self):
        self.assertIsNone(updater.parse_version(None))
        self.assertIsNone(updater.parse_version('unreleased'))

    def test_gnome_family_target_selection(self):
        self.assertEqual(updater.family_for(42), 'legacy')
        self.assertEqual(updater.family_for(44), 'legacy')
        self.assertEqual(updater.family_for(45), 'modern')
        self.assertEqual(updater.family_for(51), 'modern')
        self.assertIsNone(updater.family_for(52))

    def test_selects_latest_stable_package_and_skips_draft_prerelease(self):
        rows = [release('v1.8.0', assets=[asset()], body='old'),
                release('v2.0.0-rc.1', prerelease=True, assets=[asset()]),
                release('v2.0.0', draft=True, assets=[asset()]),
                release('v1.10.0', assets=[asset()])]
        selected, incomplete = updater.select_release(rows, 'modern', '1.9.0')
        self.assertEqual(selected[0], '1.10.0')
        self.assertFalse(incomplete)

    def test_no_stable_or_no_matching_asset(self):
        selected, _ = updater.select_release([release('v1.0.0-rc.1', prerelease=True,
            assets=[asset()])], 'modern', None)
        self.assertIsNone(selected)
        selected, missing = updater.select_release([release('v1.0.0', assets=[asset('legacy')])],
                                                   'modern', None)
        self.assertIsNone(selected)
        self.assertTrue(missing)

    def test_current_or_newer_installed_version_is_not_offered(self):
        rows = [release('v1.0.0', assets=[asset()])]
        self.assertIsNone(updater.select_release(rows, 'modern', '1.0.0')[0])
        self.assertIsNone(updater.select_release(rows, 'modern', '2.0.0')[0])

    def test_manifest_sha256_and_reject_mismatch_or_missing(self):
        content = b'package'
        digest = hashlib.sha256(content).hexdigest()
        manifest = f'{digest}  quota-panel-modern.shell-extension.zip\n'.encode()
        self.assertEqual(updater.manifest_digest(manifest,
            'quota-panel-modern.shell-extension.zip'), digest)
        with self.assertRaises(ValueError):
            updater.manifest_digest(manifest, 'other.zip')
        with self.assertRaises(ValueError):
            updater.verify_digest(content, 'sha256:' + '0' * 64)

    def test_rejects_foreign_http_hosts_and_untrusted_redirects(self):
        with self.assertRaises(ValueError):
            updater.fetch('http://api.github.com/releases')
        with self.assertRaises(ValueError):
            updater.fetch('https://evil.example/releases')
        class FakeOpener:
            def __init__(self, handler):
                self.handler = handler
            def open(self, request, timeout):
                class Response:
                    def __enter__(self): return self
                    def __exit__(self, *args): pass
                    def geturl(self): return 'https://evil.example/payload'
                    def read(self, size): return b''
                return Response()
        original = updater.urllib.request.build_opener
        updater.urllib.request.build_opener = lambda handler: FakeOpener(handler)
        try:
            with self.assertRaises(ValueError):
                updater.fetch('https://api.github.com/repos/kassio8/quota-panel-gnome/releases')
        finally:
            updater.urllib.request.build_opener = original

    def test_package_metadata_uuid_semver_and_gnome_compatibility(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'valid.zip'
            archive.write_bytes(zip_bytes())
            self.assertEqual(updater.metadata_from_zip(archive, 'modern', 46), '1.2.0')
            archive.write_bytes(zip_bytes(version='unknown'))
            with self.assertRaises(ValueError):
                updater.metadata_from_zip(archive, 'modern', 46)
            archive.write_bytes(zip_bytes(uuid='other@example'))
            with self.assertRaises(ValueError):
                updater.metadata_from_zip(archive, 'modern', 46)
            archive.write_bytes(zip_bytes(shell='51'))
            with self.assertRaises(ValueError):
                updater.metadata_from_zip(archive, 'modern', 46)

    def test_rejects_traversal_duplicate_and_symlink_zip_entries(self):
        for mode, name in [(0o100644, '../escape'), (0o120777, 'link')]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                archive_path = Path(directory) / 'bad.zip'
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as archive:
                    archive.writestr('metadata.json', json.dumps({'uuid': updater.UUID,
                        'distribution-version': '1.2.0', 'shell-version': ['46']}))
                    archive.writestr('extension.js', 'x')
                    info = zipfile.ZipInfo(name)
                    info.external_attr = mode << 16
                    archive.writestr(info, 'bad')
                archive_path.write_bytes(stream.getvalue())
                with self.assertRaises(ValueError):
                    updater.metadata_from_zip(archive_path, 'modern', 46)

    def test_install_keeps_recoverable_previous_version_and_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            schema = 'org.gnome.shell.extensions.codex-quota'
            schemas = target / 'schemas'
            schemas.mkdir()
            xml = ROOT / 'schemas' / f'{schema}.gschema.xml'
            (schemas / xml.name).write_bytes(xml.read_bytes())
            subprocess.run(['glib-compile-schemas', '--strict', str(schemas)],
                           check=True, timeout=10)
            environment = dict(os.environ, XDG_CONFIG_HOME=str(Path(directory) / 'config'),
                               GSETTINGS_BACKEND='keyfile', GSETTINGS_SCHEMA_DIR=str(schemas))

            def settings(*args):
                return subprocess.run(['gsettings', *args], env=environment, text=True,
                                      capture_output=True, check=True, timeout=10).stdout.strip()

            settings('set', schema, 'icon-size', '24')
            settings('set', schema, 'codex-path', '/configured/codex')
            package = Path(directory) / 'with-schema.zip'
            with zipfile.ZipFile(io.BytesIO(blob)) as source, zipfile.ZipFile(package, 'w') as output:
                for name in source.namelist():
                    if name == 'metadata.json':
                        metadata = json.loads(source.read(name))
                        metadata['settings-schema'] = schema
                        output.writestr(name, json.dumps(metadata))
                    elif not name.startswith('schemas/'):
                        output.writestr(name, source.read(name))
                for path in schemas.iterdir():
                    output.write(path, f'schemas/{path.name}')
            blob = package.read_bytes()
            info['digest'] = 'sha256:' + hashlib.sha256(blob).hexdigest()

            with patch.object(updater, 'fetch', return_value=blob):
                self.assertEqual(updater.install(info, target), '1.2.0')
            self.assertEqual(settings('get', schema, 'icon-size'), '24')
            self.assertEqual(settings('get', schema, 'codex-path'), "'/configured/codex'")
            self.assertTrue((target / 'extension.js').is_file())
            self.assertEqual((target / 'codex-path.txt').read_text(), '/user/codex\n')
            self.assertEqual((target.with_name('extension.quota-panel-backup') / 'old.js').read_text(), 'old')

    def update_fixture(self, directory):
        target = Path(directory) / 'extension'
        target.mkdir()
        (target / 'metadata.json').write_text(json.dumps({
            'uuid': updater.UUID, 'distribution-version': '1.0.0'}))
        (target / 'codex-path.txt').write_text('/user/codex\n')
        (target / 'old.js').write_text('old')
        blob = zip_bytes()
        info = {'asset_name': updater.ASSETS['modern'], 'family': 'modern', 'shell': 46,
                'version': '1.2.0', 'asset_url': asset()['url'],
                'digest': 'sha256:' + hashlib.sha256(blob).hexdigest()}
        return target, blob, info

    def test_exchange_failure_keeps_installation_and_backup(self):
        for code in (errno.EOPNOTSUPP, errno.EIO):
            with self.subTest(errno=code), tempfile.TemporaryDirectory() as directory:
                target, blob, info = self.update_fixture(directory)
                backup = target.with_name('extension.quota-panel-backup')
                backup.mkdir()
                (backup / 'metadata.json').write_text(json.dumps({'uuid': updater.UUID}))
                (backup / 'previous').write_text('previous')
                def fail(*_args):
                    updater.ctypes.set_errno(code)
                    return -1

                with patch.object(updater, 'fetch', return_value=blob), patch.object(
                    updater.ctypes, 'CDLL'
                ) as libc:
                    libc.return_value.renameat2.side_effect = fail
                    with self.assertRaises(OSError) as error:
                        updater.install(info, target)
                    self.assertEqual(error.exception.errno, code)
                self.assertEqual((target / 'old.js').read_text(), 'old')
                self.assertEqual((backup / 'previous').read_text(), 'previous')

    def test_removed_installation_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)

            def uninstall(*_args):
                for path in target.iterdir():
                    path.unlink()
                target.rmdir()
                return blob

            with patch.object(updater, 'fetch', side_effect=uninstall):
                with self.assertRaisesRegex(ValueError, 'removida ou alterada'):
                    updater.install(info, target)
            self.assertFalse(target.exists())

    def test_removal_after_final_check_still_cannot_recreate_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            exchange = updater.exchange_directories

            def uninstall_then_exchange(left, right):
                for path in right.iterdir():
                    path.unlink()
                right.rmdir()
                exchange(left, right)

            with patch.object(updater, 'fetch', return_value=blob), patch.object(
                updater, 'exchange_directories', side_effect=uninstall_then_exchange
            ):
                with self.assertRaises(FileNotFoundError):
                    updater.install(info, target)
            self.assertFalse(target.exists())

    def test_foreign_backup_blocks_repeated_attempts_before_download(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            backup = target.with_name('extension.quota-panel-backup')
            backup.mkdir()
            (backup / 'unrelated').write_text('keep')
            with patch.object(updater, 'fetch', return_value=blob) as fetch:
                for _ in range(2):
                    with self.assertRaisesRegex(ValueError, 'Conflito no destino do backup'):
                        updater.install(info, target)
                fetch.assert_not_called()
            self.assertEqual((backup / 'unrelated').read_text(), 'keep')
            self.assertEqual((target / 'old.js').read_text(), 'old')
            self.assertEqual(list(target.parent.glob('.quota-panel-recovery-*')), [])

    def test_backup_metadata_link_is_not_used_to_identify_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            backup = target.with_name('extension.quota-panel-backup')
            backup.mkdir()
            metadata = backup / 'metadata.json'
            metadata.symlink_to(target / 'metadata.json')
            with patch.object(updater, 'fetch', return_value=blob) as fetch:
                with self.assertRaisesRegex(ValueError, 'Conflito no destino do backup'):
                    updater.install(info, target)
                fetch.assert_not_called()
            self.assertTrue(metadata.is_symlink())
            self.assertEqual((target / 'old.js').read_text(), 'old')

    def test_pending_recovery_blocks_repeated_attempts_before_download(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            recovery = target.parent / '.quota-panel-recovery-pending'
            previous = recovery / 'previous'
            previous.mkdir(parents=True)
            (previous / 'unique-copy').write_text('keep')
            with patch.object(updater, 'fetch', return_value=blob) as fetch:
                for _ in range(2):
                    with self.assertRaisesRegex(ValueError, 'Recuperação pendente'):
                        updater.install(info, target)
                fetch.assert_not_called()
            self.assertEqual((previous / 'unique-copy').read_text(), 'keep')
            self.assertEqual((target / 'old.js').read_text(), 'old')
            self.assertEqual(list(target.parent.glob('.quota-panel-recovery-*')), [recovery])

    def test_conflict_during_download_is_checked_again_before_exchange(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            backup = target.with_name('extension.quota-panel-backup')

            def download(*_args):
                backup.write_text('keep')
                return blob

            with patch.object(updater, 'fetch', side_effect=download):
                with self.assertRaisesRegex(ValueError, 'Conflito no destino do backup'):
                    updater.install(info, target)
            self.assertEqual(backup.read_text(), 'keep')
            self.assertEqual((target / 'old.js').read_text(), 'old')
            self.assertEqual(list(target.parent.glob('.quota-panel-recovery-*')), [])

    def test_late_conflict_keeps_previous_version_and_blocks_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            backup = target.with_name('extension.quota-panel-backup')
            exchange = updater.exchange_directories

            def exchange_then_create_conflict(left, right):
                exchange(left, right)
                backup.write_text('keep')

            with patch.object(updater, 'fetch', return_value=blob), patch.object(
                updater, 'exchange_directories', side_effect=exchange_then_create_conflict
            ):
                self.assertEqual(updater.install(info, target), '1.2.0')
            self.assertEqual(backup.read_text(), 'keep')
            pending = list(target.parent.glob('.quota-panel-recovery-*'))
            self.assertEqual(len(pending), 1)
            backup.unlink()
            with patch.object(updater, 'fetch', return_value=blob) as fetch:
                with self.assertRaisesRegex(ValueError, 'Recuperação pendente'):
                    updater.install(dict(info, version='1.3.0'), target)
                fetch.assert_not_called()
            self.assertTrue((target / 'extension.js').is_file())
            self.assertEqual((pending[0] / 'previous' / 'old.js').read_text(), 'old')
            self.assertEqual(list(target.parent.glob('.quota-panel-recovery-*')), pending)

    def test_sigkill_at_exchange_boundary_keeps_installation_and_old_version(self):
        worker = """
import json, os, signal, sys
from pathlib import Path
from tests.test_updater import updater
target, phase = Path(sys.argv[1]), sys.argv[2]
updater.fetch = lambda *_: target.with_name('fixture.zip').read_bytes()
exchange = updater.exchange_directories
def interrupted(left, right):
    if phase == 'after':
        exchange(left, right)
    os.kill(os.getpid(), signal.SIGKILL)
updater.exchange_directories = interrupted
updater.install(json.loads(sys.argv[3]), target)
"""
        for phase in ('before', 'after'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                target, blob, info = self.update_fixture(root)
                (root / 'fixture.zip').write_bytes(blob)
                result = subprocess.run([sys.executable, '-c', worker, str(target),
                    phase, json.dumps(info)], cwd=ROOT, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, -signal.SIGKILL, result.stderr)
                self.assertTrue(target.is_dir())
                self.assertEqual((target / 'codex-path.txt').read_text(), '/user/codex\n')
                if phase == 'before':
                    self.assertTrue((target / 'old.js').is_file())
                else:
                    self.assertTrue((target / 'extension.js').is_file())
                    backups = [path for path in root.rglob('old.js') if target not in path.parents]
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(backups[0].read_text(), 'old')

    def test_install_requires_verifiable_integrity_and_preserves_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            info['digest'] = None
            original_fetch = updater.fetch
            updater.fetch = lambda url, limit: blob
            try:
                with self.assertRaisesRegex(ValueError, 'verificável'):
                    updater.install(info, target)
            finally:
                updater.fetch = original_fetch
            self.assertEqual((target / 'old.js').read_text(), 'old')

    def test_install_uses_same_release_checksum_manifest_and_rejects_divergence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blob = zip_bytes()
            digest = hashlib.sha256(blob).hexdigest()
            manifest = f'{digest}  {updater.ASSETS["modern"]}\n'.encode()
            asset_url = 'https://api.github.com/repos/kassio8/quota-panel-gnome/releases/assets/1'
            manifest_url = 'https://api.github.com/repos/kassio8/quota-panel-gnome/releases/assets/2'
            original_fetch = updater.fetch
            original_run = updater.subprocess.run
            updater.fetch = lambda url, limit: blob if url == asset_url else manifest
            updater.subprocess.run = lambda *args, **kwargs: None
            info = {'asset_name': updater.ASSETS['modern'], 'family': 'modern', 'shell': 46,
                    'version': '1.2.0', 'asset_url': asset_url, 'digest': None,
                    'manifest_url': manifest_url,
                    'manifest_digest': 'sha256:' + hashlib.sha256(manifest).hexdigest()}
            try:
                target, _, _ = self.update_fixture(root)
                self.assertEqual(updater.install(info, target), '1.2.0')
                bad_root = root / 'rejected'
                bad_root.mkdir()
                bad_target, _, _ = self.update_fixture(bad_root)
                info['digest'] = 'sha256:' + digest
                bad_manifest = f'{"0" * 64}  {updater.ASSETS["modern"]}\n'.encode()
                updater.fetch = lambda url, limit: blob if url == asset_url else bad_manifest
                info['manifest_digest'] = 'sha256:' + hashlib.sha256(bad_manifest).hexdigest()
                with self.assertRaisesRegex(ValueError, 'diverge'):
                    updater.install(info, bad_target)
                self.assertEqual((bad_target / 'old.js').read_text(), 'old')
            finally:
                updater.fetch = original_fetch
                updater.subprocess.run = original_run

    def test_install_rejects_equal_or_older_version_even_with_legacy_override(self):
        for installed in ('1.2.0+local', '2.0.0'):
            for extra in ({}, {'allow_downgrade': True, 'installed': '1.0.0'}):
                with self.subTest(installed=installed, extra=extra), tempfile.TemporaryDirectory() as directory:
                    target, blob, info = self.update_fixture(directory)
                    metadata = {'uuid': updater.UUID, 'distribution-version': installed}
                    (target / 'metadata.json').write_text(json.dumps(metadata))
                    with patch.object(updater, 'fetch', return_value=blob) as fetch:
                        with self.assertRaisesRegex(ValueError, 'não será feito downgrade'):
                            updater.install(dict(info, **extra), target)
                        fetch.assert_not_called()
                    self.assertEqual(json.loads((target / 'metadata.json').read_text()), metadata)
                    self.assertFalse(target.with_name('extension.quota-panel-backup').exists())

    def test_install_rejects_older_zip_disguised_as_newer_version(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            metadata = {'uuid': updater.UUID, 'distribution-version': '2.0.0'}
            (target / 'metadata.json').write_text(json.dumps(metadata))
            with patch.object(updater, 'fetch', return_value=blob):
                with self.assertRaisesRegex(ValueError, 'Versão do pacote diverge'):
                    updater.install(dict(info, version='3.0.0'), target)
            self.assertEqual(json.loads((target / 'metadata.json').read_text()), metadata)
            self.assertFalse(target.with_name('extension.quota-panel-backup').exists())

    def test_install_migrates_unknown_distribution_version(self):
        with tempfile.TemporaryDirectory() as directory:
            target, blob, info = self.update_fixture(directory)
            metadata = {'uuid': updater.UUID, 'version': 7}
            (target / 'metadata.json').write_text(json.dumps(metadata))
            with patch.object(updater, 'fetch', return_value=blob):
                self.assertEqual(updater.install(info, target), '1.2.0')
            self.assertEqual(json.loads((target / 'metadata.json').read_text())['distribution-version'], '1.2.0')
            backup = target.with_name('extension.quota-panel-backup')
            self.assertEqual(json.loads((backup / 'metadata.json').read_text()), metadata)
            self.assertEqual((target / 'codex-path.txt').read_text(), '/user/codex\n')

    def test_release_pagination_returns_partial_history_as_incomplete(self):
        original = updater.fetch
        calls = []
        def fake_fetch(url, limit=updater.MAX_API):
            calls.append(url)
            if url.endswith('page=1'):
                return json.dumps([{'tag_name': f'v1.{i}.0'} for i in range(100)]).encode()
            raise OSError('offline after first page')
        updater.fetch = fake_fetch
        try:
            rows, complete = updater.get_releases()
        finally:
            updater.fetch = original
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(rows), 100)
        self.assertFalse(complete)

    def test_active_update_lock_prevents_another_check(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'extension'
            lock_path = target.parent / '.codex-quota-update.lock'
            with lock_path.open('a+') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = updater.check(target)
                self.assertEqual(result['status'], 'busy')

    def test_cumulative_release_notes_are_sorted_deduplicated_and_stable_only(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            target.mkdir(exist_ok=True)
            (target / 'metadata.json').write_text(json.dumps({'distribution-version': '1.0.0'}))
            rows = [release('v1.2.0', assets=[asset()], body='middle'),
                    release('v1.4.0', assets=[asset()], body='latest'),
                    release('v1.3.0', body='companion notes without asset'),
                    release('v1.1.0', assets=[asset()], body='first'),
                    release('v1.1.0', assets=[asset()], body='duplicate'),
                    release('v1.3.0-rc.1', prerelease=True, assets=[asset()], body='preview')]
            old_shell, old_releases = updater.shell_major, updater.get_releases
            updater.shell_major = lambda: 46
            updater.get_releases = lambda: (rows, True)
            try:
                info = updater.check(target)
            finally:
                updater.shell_major, updater.get_releases = old_shell, old_releases
            self.assertEqual([item['version'] for item in info['notes']], ['1.4.0', '1.3.0', '1.2.0', '1.1.0'])
            self.assertEqual([item['body'] for item in info['notes']], ['latest', 'companion notes without asset', 'middle', 'first'])
            self.assertFalse(info['incomplete'])
            self.assertNotIn('history', info)

    def test_release_check_is_read_only_and_repeatable_after_decline(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'extension'
            target.mkdir()
            (target / 'metadata.json').write_text(json.dumps({'uuid': updater.UUID,
                'distribution-version': '1.0.0'}))
            rows = [release('v1.1.0', assets=[asset()], body='new changes')]
            old_shell, old_releases = updater.shell_major, updater.get_releases
            updater.shell_major = lambda: 46
            updater.get_releases = lambda: (rows, True)
            try:
                before = sorted(path.name for path in target.iterdir())
                first = updater.check(target)
                second = updater.check(target)
                self.assertEqual(first['version'], '1.1.0')
                self.assertEqual(second['version'], '1.1.0')
                self.assertEqual(sorted(path.name for path in target.iterdir()), before)
                self.assertFalse((target.parent / '.codex-quota-update.lock').exists())
            finally:
                updater.shell_major, updater.get_releases = old_shell, old_releases

    def test_ui_contains_manual_confirmation_and_safe_text_rendering(self):
        source = (ROOT / 'updater-ui.js').read_text()
        self.assertIn("label: 'Agora não'", source)
        self.assertIn("label: 'Atualizar'", source)
        self.assertIn("cancel.connect('clicked', () => app.quit())", source)
        self.assertIn("update.connect('clicked', () => beginInstall(info))", source)
        for control in ('Versões anteriores…', 'Reinstalar versão', 'Reinstalar uma versão anterior…',
                        'Gtk.DropDown', 'allow_downgrade'):
            self.assertNotIn(control, source)
        self.assertIn("safeNotes", source)
        self.assertIn("communicate_utf8_async", source)
        self.assertNotIn('set_timeout', source)
        start, end = source.index('function safeNotes'), source.index('\nfunction safeMarkdown')
        malicious = '## Novidades\n- Corrigido\n<script>alert(1)</script> [link](javascript:alert(2))'
        script = source[start:end] + '\nconsole.log(safeNotes(' + json.dumps(malicious) + '));'
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True)
        self.assertNotIn('<script>', result.stdout)
        self.assertNotIn('javascript:', result.stdout)
        self.assertIn('Novidades', result.stdout)


if __name__ == '__main__':
    unittest.main()
