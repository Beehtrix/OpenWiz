#!/usr/bin/env python3
from io import BytesIO
import json
from pathlib import Path
from shlex import quote
import sys
import tarfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'install' / 'drivers'))
import test_fetch as base

REFUSAL = 'fetch integrity refused: Driver fetcher: driver.tar.gz'
MARKER_DRIVER = HERE / 'fixtures' / 'driver' / 'mark-version'


class DriverIntegrity(base.FetchTests):
    def marked_release(self):
        package, folder = self.release('synthetic-host', '1.3.0', 'd' * 40)
        marker = Path(self.tmp.name) / 'run-marker'
        program = MARKER_DRIVER.read_text().replace('@RUN_MARKER@', quote(str(marker))).encode()
        with tarfile.open(folder / 'driver.tar.gz', 'r:gz') as archive:
            files = [(member, archive.extractfile(member).read()) for member in archive]
        metadata = folder / 'manifest.json'
        manifest = json.loads(metadata.read_bytes())
        with tarfile.open(folder / 'driver.tar.gz', 'w:gz', format=tarfile.USTAR_FORMAT) as archive:
            for member, data in files:
                if member.name == 'driver':
                    data = program
                    member.size = len(data)
                    entry = next(row for row in manifest['files'] if row['path'] == member.name)
                    entry['sha256'] = base.sha(data)
                archive.addfile(member, BytesIO(data))
        metadata.write_text(json.dumps(manifest))
        package['sha256'] = self.rewrite_sums(folder)
        return package, folder, marker

    def rewrite_sums(self, folder):
        archive_sha = base.sha((folder / 'driver.tar.gz').read_bytes())
        manifest_sha = base.sha((folder / 'manifest.json').read_bytes())
        (folder / 'SHA256SUMS').write_text(
            f'{archive_sha}  driver.tar.gz\n{manifest_sha}  manifest.json\n')
        return archive_sha

    def assert_integrity_refusal(self, package, folder, marker):
        self.publish(package, folder)
        code, out, err = self.add(answer='yes')
        self.assertFalse(marker.exists())
        self.assertEqual(code, 1, out)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(err, '')
        self.assertEqual(json.loads(out)['error'], REFUSAL)

    def test_checked_release_runs_version_and_installs(self):
        # comment-ok: catches: a dead run-marker seam or a valid release refused before activation.
        package, folder, marker = self.marked_release()
        self.publish(package, folder)
        installed, _ = self.assert_ok(self.add(answer='yes'))
        self.assertEqual(installed['version'], package['version'])
        self.assertEqual(installed['sha256'], package['sha256'])
        self.assertEqual(marker.read_text(), 'ran\n')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((self.root / 'drivers/synthetic-host/driver').read_bytes(),
                         MARKER_DRIVER.read_text().replace('@RUN_MARKER@', quote(str(marker))).encode())

    def test_changed_archive_byte_is_refused(self):
        # comment-ok: catches: trusting the archive contents without checking the pinned archive bytes.
        package, folder, marker = self.marked_release()
        archive = folder / 'driver.tar.gz'
        content = bytearray(archive.read_bytes())
        content[4] ^= 1
        archive.write_bytes(content)
        self.rewrite_sums(folder)
        self.assert_integrity_refusal(package, folder, marker)

    def test_swapped_manifest_is_refused(self):
        # comment-ok: catches: accepting a manifest for a different release despite consistent checksums.
        package, folder, marker = self.marked_release()
        manifest = folder / 'manifest.json'
        swapped = json.loads(manifest.read_bytes())
        swapped['version'] = '1.2.3'
        manifest.write_text(json.dumps(swapped))
        self.rewrite_sums(folder)
        self.assert_integrity_refusal(package, folder, marker)

    def test_checksum_naming_another_file_is_refused(self):
        # comment-ok: catches: checking the digest without binding it to the required asset name.
        package, folder, marker = self.marked_release()
        sums = folder / 'SHA256SUMS'
        sums.write_text(sums.read_text().replace('  driver.tar.gz\n', '  other.tar.gz\n'))
        self.assert_integrity_refusal(package, folder, marker)

    def test_failed_read_keeps_previous_install_and_retry_uses_checked_release(self):
        # comment-ok: catches: changing the selected install on a failed read or losing unrelated data on retry.
        prior = self.package()
        self.publish(prior, base.FIXTURES / 'good')
        self.assert_ok(self.add(answer='yes'))
        settings = self.root / 'owner-settings.json'
        settings.write_text('synthetic settings\n')
        before = {path.relative_to(self.root): path.read_bytes() if path.is_file() else None
                  for path in self.root.rglob('*')}
        package, folder, marker = self.marked_release()
        self.publish(package, folder)
        manifest_route = (f'/{package["repository"]}/releases/download/'
                          f'v{package["version"]}/manifest.json')
        self.route('github.com', manifest_route, None)
        self.assert_refused(self.update(), 'the pinned release could not be downloaded')
        self.assertFalse(marker.exists())
        self.assertEqual(len(self.calls), 1)
        self.assertEqual({path.relative_to(self.root): path.read_bytes() if path.is_file() else None
                          for path in self.root.rglob('*')}, before)

        self.route('github.com', manifest_route, (folder / 'manifest.json').read_bytes())
        result, _ = self.assert_ok(self.update())
        self.assertEqual(result['updated'][0]['to'], package['version'])
        self.assertEqual(marker.read_text(), 'ran\n')
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.server.seen.count(('github.com', manifest_route)), 2)
        self.assertEqual(settings.read_text(), 'synthetic settings\n')


def load_tests(loader, _tests, _pattern):
    names = [name for name in loader.getTestCaseNames(DriverIntegrity) if name in vars(DriverIntegrity)]
    return unittest.TestSuite(DriverIntegrity(name) for name in names)


if __name__ == '__main__':
    unittest.main()
