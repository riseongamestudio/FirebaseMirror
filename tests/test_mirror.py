"""Adversarial offline checks for the producer contract, without real accounts."""
from dataclasses import replace
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

import mirror
from examples.fixture_adapter import MemoryGitHub, MemoryHttp, archive_bytes, package, packages, seed

TOOLING = None


def setUpModule():
    global TOOLING
    TOOLING = mirror.load_tooling(mirror.ROOT / ".riseon-tooling")


class Response(io.BytesIO):
    status = 200

    def __init__(self, data=b"ok", headers=None):
        super().__init__(data)
        self.headers = headers or {}


def gh_result(status, body=None, *, headers=None, stderr="diagnostic", code=None):
    lines = [f"HTTP/2.0 {status} Status"] + [f"{k}: {v}" for k, v in (headers or {"Content-Type": "application/json"}).items()]
    return subprocess.CompletedProcess([], (0 if status == 200 else 1) if code is None else code,
        "\n".join(lines) + "\n\n" + json.dumps(body), stderr)


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="mirror-tests-")
        self.addCleanup(self.folder.cleanup)
        self.receipt = Path(self.folder.name) / "receipt.json"
        self.summary = Path(self.folder.name) / "nested/summary.md"
        self.github = MemoryGitHub()
        self.producer = mirror.Producer(TOOLING, self.github, MemoryHttp(self.github))

    def run_inventory(self, inventory):
        with patch('sys.stderr', new_callable=io.StringIO):
            code = mirror.run(lambda: iter(inventory), self.producer, self.receipt, self.summary)
        return code, json.loads(self.receipt.read_bytes())

    def assert_error(self, code, action):
        with self.assertRaises(mirror.MirrorError) as caught:
            action()
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_all_versions_modules_and_provenance(self):
        code, receipt = self.run_inventory(list(packages()))
        self.assertEqual(code, 0)
        self.assertEqual(receipt['summary'], dict(discovered=4, existing=0, mirrored=3, **{'404': 1}, rejected=0, failed=0))
        self.assertEqual(len({(p['name'], p['version']) for p in receipt['packages']}), 4)
        row = receipt['packages'][0]
        self.assertEqual(row['provenance']['sha'], 'a' * 40)
        self.assertEqual(row['provenance']['license'], 'MIT')
        self.assertEqual(row['result']['license'], 'MIT')
        self.assertEqual(row['result']['licenseFiles']['LICENSE.md'], hashlib.sha256(b'MIT fixture license\n').hexdigest())
        self.assertIn('INDEX_NOT_REQUESTED', self.summary.read_text())

    def test_firebase_native_binary_exceeds_riseon_default_but_remains_bounded(self):
        self.assertEqual(TOOLING[0].MAX_FILE_BYTES, 32 * 1024 * 1024)
        self.assertEqual(TOOLING[0].MAX_ARCHIVE_FILE_BYTES, 1024 * 1024 * 1024)
        data = archive_bytes(extra={'Plugins/native.so': b'\0' * (33 * 1024 * 1024)})
        item = replace(package(), read=lambda: mirror.ReadResult(data, package().provenance.url, 200),
                       provenance=replace(package().provenance, digest=None))
        state, info = self.producer.publish(item)
        self.assertEqual(state, 'mirrored')
        self.assertEqual(next(iter(self.github.blobs.values())), data)
        self.assertEqual(info['digest'], 'sha256:' + hashlib.sha256(data).hexdigest())

    def test_vendor_bytes_preserved_exactly(self):
        item = package()
        original = item.read().data
        self.producer.publish(item)
        self.assertEqual(next(iter(self.github.blobs.values())), original)
        self.assertEqual(TOOLING[2].read_archive(self._write(original))['Runtime/Vendor.cs'], b'// Vendor bytes stay unchanged.\n')

    def _write(self, data):
        path = Path(self.folder.name) / 'archive.tgz'
        path.write_bytes(data)
        return path

    def test_resume_existing_never_reads_or_uploads_upstream(self):
        item = package()
        seed(self.github, item)
        state, info = self.producer.publish(replace(item, read=Mock(side_effect=AssertionError('upstream read'))))
        self.assertEqual(state, 'existing')
        self.assertTrue(info['assetId'] > 0)
        self.assertEqual(self.github.writes, [])

    def test_partial_module_and_rerun_resume(self):
        good, bad, later = package(), package('com.example.bad', data=b'broken'), package(version='2.0.0')
        code, receipt = self.run_inventory([good, bad, later])
        self.assertEqual(code, 1)
        self.assertTrue(receipt['partial'])
        self.assertEqual(receipt['summary']['mirrored'], 2)
        self.assertEqual(receipt['summary']['rejected'], 1)
        writes = len(self.github.writes)
        code, receipt = self.run_inventory([good, package('com.example.bad'), later])
        self.assertEqual(code, 0)
        self.assertEqual(receipt['summary']['existing'], 2)
        self.assertEqual(receipt['summary']['mirrored'], 1)
        self.assertEqual(len(self.github.writes) - writes, 1)

    def test_source_schema_validated_completely_before_writes(self):
        for inventory in ([], [package(), None], [package(), package()],
                          [replace(package(), version='01.0.0')], [replace(package(), notes='')]):
            with self.subTest(inventory=repr(inventory)[:60]):
                code, receipt = self.run_inventory(inventory)
                self.assertEqual(code, 1)
                self.assertEqual(receipt['errors'][0]['code'], 'E_SOURCE_SCHEMA')
                self.assertEqual(self.github.writes, [])

    def test_discovery_generator_failure_before_any_write(self):
        def discover():
            yield package()
            raise mirror.MirrorError('E_SOURCE_SCHEMA', 'Upstream layout changed')
        with patch('sys.stderr', new_callable=io.StringIO):
            code = mirror.run(discover, self.producer, self.receipt, self.summary)
        self.assertEqual(code, 1)
        self.assertEqual(self.github.writes, [])

    def test_discovery_budget(self):
        with patch.object(mirror, 'MAX_DISCOVERED', 1):
            code, receipt = self.run_inventory([package(), package(version='2.0.0')])
        self.assertEqual(code, 1)
        self.assertEqual(receipt['errors'][0]['code'], 'E_BUDGET')
        self.assertEqual(self.github.writes, [])

    def test_only_explicit_source_404_is_unavailable(self):
        state, info = self.producer.publish(package(status=404))
        self.assertEqual((state, info['status']), ('404', 404))
        for result in (None, mirror.ReadResult(None, package().provenance.url, 403),
                       mirror.ReadResult(b'foo', package().provenance.url, 502),
                       mirror.ReadResult(None, 'https://other.example/file', 404)):
            with self.subTest(result=result):
                self.assert_error('E_SOURCE_SCHEMA', lambda: self.producer.publish(replace(package(), read=lambda: result)))
        self.assertEqual(self.github.writes, [])

    def test_provenance_schema(self):
        for key, value in [('url', 'http://vendor.example/sdk'), ('url', 'https://x.example/a?key=hidden'),
                           ('url', 'https://user:pass@x.example/a'), ('url', 'https://x.example/a#secret'),
                           ('license', ''), ('sha', 'main'), ('digest', 'sha256:no'), ('ref', '')]:
            with self.subTest(key=key, value=value):
                item = package()
                self.assert_error('E_SOURCE_SCHEMA', lambda: mirror.validate_package(
                    replace(item, provenance=replace(item.provenance, **{key: value})), TOOLING[1]))

    def test_corrupt_wrong_root_name_version_and_manifest(self):
        invalid = [b'broken', b'', archive_bytes(root='other'), archive_bytes(name='com.wrong'),
            archive_bytes(version='2.0.0'), archive_bytes(manifest={'name':'com.example.sdk','version':'1.0.0','dependencies':{'x':'*'}}),
            archive_bytes(extra={'../escape':b'x'}), archive_bytes(extra={'package.json':b'{"name":"a","name":"b"}'}),
            archive_bytes(extra={'file':b'x','file/child':b'y'})]
        for data in invalid:
            with self.subTest(digest=hashlib.sha256(data).hexdigest()):
                item = replace(package(), read=lambda: mirror.ReadResult(data, package().provenance.url, 200))
                self.assert_error('E_ARCHIVE', lambda: self.producer.publish(item))
        self.assertEqual(self.github.writes, [])

    def test_missing_manifest_links_and_duplicate_members(self):
        for kind in ('missing', 'symlink', 'duplicate'):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:gz') as archive:
                if kind != 'missing':
                    data = json.dumps({'name':'com.example.sdk','version':'1.0.0'}).encode()
                    info = tarfile.TarInfo('package/package.json'); info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
                if kind == 'symlink':
                    info = tarfile.TarInfo('package/link'); info.type = tarfile.SYMTYPE; info.linkname = '../file'
                    archive.addfile(info)
                if kind == 'duplicate':
                    archive.addfile(info, io.BytesIO(data))
            self.assert_error('E_ARCHIVE', lambda: self.producer.archive(output.getvalue(), package()))

    def test_compressed_file_total_member_budgets(self):
        data = archive_bytes()
        for key, limit in [('MAX_ARCHIVE_BYTES', len(data)-1), ('MAX_ARCHIVE_FILE_BYTES', 8), ('MAX_ARCHIVE_TOTAL_BYTES', 10), ('MAX_FILES', 1)]:
            with self.subTest(key=key), patch.object(TOOLING[0], key, limit):
                self.assert_error('E_ARCHIVE', lambda: self.producer.archive(data, package()))

    def test_expected_digest_mismatch(self):
        item = package()
        item = replace(item, provenance=replace(item.provenance, digest='sha256:'+'0'*64))
        self.assert_error('E_DIGEST', lambda: self.producer.publish(item))
        self.assertEqual(self.github.writes, [])

    def test_starter_zero_size_never_written(self):
        seed(self.github, package())
        asset = self.github.release('1.0.0')['assets'][0]
        for state, size in [('starter', 0), ('uploaded', 0), ('starter', 100)]:
            with self.subTest(state=state, size=size):
                asset.update(state=state, size=size)
                error = self.assert_error('ASSET_PENDING', lambda: self.producer.publish(package()))
                self.assertIn(str(asset['id']), str(error))
        self.assertEqual(self.github.writes, [])

    def test_existing_bad_digest_size_url_duplicate_are_rejected(self):
        item = package()
        seed(self.github, item)
        release = self.github.release(item.version)
        asset = release['assets'][0]
        for key, value, code in [('digest', 'sha256:'+'0'*64, 'E_DIGEST'),
                                 ('size', asset['size']+1, 'E_TRUNCATED'),
                                 ('browser_download_url', 'https://wrong.example/a', 'E_GH_SCHEMA'),
                                 ('id', None, 'E_GH_SCHEMA')]:
            old = asset[key]; asset[key] = value
            try:
                self.assert_error(code, lambda: self.producer.publish(item))
            finally:
                asset[key] = old
        release['assets'].append(dict(asset))
        self.assert_error('E_GH_SCHEMA', lambda: self.producer.publish(item))
        self.assertEqual(self.github.writes, [])

    def test_upload_502_but_completed_is_reconciled(self):
        upload = self.github.upload
        def fail_after(version, path):
            upload(version, path)
            raise mirror.MirrorError('E_GH_WRITE', 'failed HTTP 502', status=502, stderr='upstream timeout')
        self.github.upload = fail_after
        state, info = self.producer.publish(package())
        self.assertEqual(state, 'mirrored')
        self.assertEqual(info['reconciledWriteError']['status'], 502)
        self.assertEqual(info['reconciledWriteError']['stderr'], 'upstream timeout')
        self.assertEqual(len([x for x in self.github.writes if x[0]=='upload']), 1)

    def test_upload_502_missing_leaves_failure_and_resumes_next_run(self):
        upload = self.github.upload
        self.github.upload = Mock(side_effect=mirror.MirrorError('E_GH_WRITE', 'HTTP 502', status=502))
        self.assert_error('E_GH_WRITE', lambda: self.producer.publish(package()))
        self.assertEqual(self.github.upload.call_count, 1)
        self.github.upload = upload
        self.assertEqual(self.producer.publish(package())[0], 'mirrored')
        self.assertEqual(len([x for x in self.github.writes if x[0]=='create']), 1)

    def test_upload_502_starter_is_pending_not_success(self):
        upload = self.github.upload
        def starter(version, path):
            upload(version, path)
            self.github.release(version)['assets'][0].update(state='starter', size=0)
            raise mirror.MirrorError('E_GH_WRITE', 'HTTP 502')
        self.github.upload = starter
        code, receipt = self.run_inventory([package()])
        self.assertEqual(code, 1)
        self.assertEqual(receipt['summary']['mirrored'], 0)
        self.assertEqual(receipt['packages'][0]['error']['code'], 'ASSET_PENDING')
        self.assertEqual(receipt['packages'][0]['error']['writeError']['code'], 'E_GH_WRITE')

    def test_create_failure_never_retries_blindly(self):
        self.github.create = Mock(side_effect=mirror.MirrorError('E_GH_WRITE','HTTP 403',status=403))
        self.assert_error('E_GH_WRITE', lambda: self.producer.publish(package()))
        self.github.create.assert_called_once()
        self.assertEqual(self.github.writes, [])

    def test_create_response_lost_but_release_exists(self):
        create = self.github.create
        def lost(item):
            create(item)
            raise mirror.MirrorError('E_GH_TRANSPORT', 'Timeout')
        self.github.create = lost
        state, info = self.producer.publish(package())
        self.assertEqual(state, 'mirrored')
        self.assertEqual(info['reconciledCreateError']['code'], 'E_GH_TRANSPORT')
        self.assertEqual(len([x for x in self.github.writes if x[0]=='create']), 1)

    def test_concurrent_asset_never_clobbered(self):
        item = package()
        item = replace(item, provenance=replace(item.provenance, digest=None))
        def create_and_upload(request):
            self.github.releases[request.version] = {'assets':[]}
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / f'{request.name}-{request.version}.tgz'
                path.write_bytes(archive_bytes(extra={'different':b'bytes'}))
                self.github.upload(request.version, path)
        self.github.create = Mock(side_effect=create_and_upload)
        self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))
        self.assertEqual(len([x for x in self.github.writes if x[0]=='upload']), 1)

    def test_doctor_and_dry_run_never_write(self):
        item = package()
        self.producer.mode = 'doctor'
        self.assert_error('ASSET_MISSING', lambda: self.producer.publish(replace(item, read=Mock(side_effect=AssertionError('read')))))
        self.producer.mode = 'dry-run'
        code, receipt = self.run_inventory([item])
        self.assertEqual(code, 0)
        self.assertEqual(receipt['summary']['validated'], 1)
        self.assertEqual(receipt['summary']['mirrored'], 0)
        self.assertEqual(self.github.writes, [])
        seed(self.github, item)
        self.producer.mode = 'doctor'
        self.assertEqual(self.producer.publish(item)[0], 'existing')
        self.assertEqual(self.github.writes, [])


class GitHubTests(unittest.TestCase):
    def client(self, results):
        run = Mock(side_effect=results)
        sleep = Mock()
        return mirror.GitHub('example/Mirror', run=run, sleep=sleep), run, sleep

    def test_only_release_http404_means_absent(self):
        client, run, sleep = self.client([gh_result(200, [])])
        self.assertIsNone(client.release('1.0.0'))
        client, run, sleep = self.client([gh_result(200, []), gh_result(404)])
        self.assertIsNone(client.release('1.0.0', refresh=True))
        self.assertEqual(run.call_count, 2)
        for status in (401, 403, 404, 422):
            with self.subTest(status=status):
                client, run, sleep = self.client([gh_result(status, stderr=f'original HTTP {status}')])
                with self.assertRaises(mirror.MirrorError) as caught:
                    client.api('repos/example/Mirror', absent404=False)
                self.assertEqual(caught.exception.status, status)
                self.assertIn('original', caught.exception.stderr)
                run.assert_called_once()
                sleep.assert_not_called()

    def test_release_401_403_do_not_create(self):
        for status in (401,403):
            client, run, sleep = self.client([gh_result(status)])
            producer = mirror.Producer(TOOLING, client, Mock())
            with self.assertRaises(mirror.MirrorError):
                producer.publish(package())
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][1], 'api')

    def test_transient_retries_bounded(self):
        for status, headers in [(502,{}), (503,{})]:
            with self.subTest(status=status):
                client, run, sleep = self.client([gh_result(status, headers=headers)]*3)
                with self.assertRaises(mirror.MirrorError) as caught:
                    client.api('endpoint', absent404=True)
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(run.call_count, 3)
                self.assertEqual(sleep.call_count, 2)

    def test_retry_success_and_long_retry_after(self):
        client, run, sleep = self.client([gh_result(502),gh_result(200,{'ok':True})])
        self.assertEqual(client.api('endpoint'), {'ok':True})
        self.assertEqual(run.call_count, 2)
        for retry in ('3600','garbage','-1'):
            client, run, sleep = self.client([gh_result(429,headers={'Retry-After':retry})])
            with self.assertRaises(mirror.MirrorError):
                client.api('endpoint')
            self.assertEqual(run.call_count, 1)

    def test_malformed_response_and_transport_never_absent(self):
        cases = [subprocess.CompletedProcess([],1,'','HTTP 403'), subprocess.TimeoutExpired('gh',120),
                 subprocess.CompletedProcess([],0,'HTTP/2.0 200 OK\nContent-Type: application/json\n\n{','')]
        for response in cases:
            client, run, sleep = self.client([response])
            with self.assertRaises(mirror.MirrorError):
                client.release('1.0.0')
            self.assertEqual(run.call_count, 1)

    def test_command_timeout_retains_bounded_stderr(self):
        client, run, sleep = self.client([subprocess.TimeoutExpired('gh',120,stderr=b'upload stalled')])
        with self.assertRaises(mirror.MirrorError) as caught:
            client.command(['release','upload','1.0.0'])
        self.assertEqual(caught.exception.code,'E_GH_TRANSPORT')
        self.assertIn('upload stalled',caught.exception.stderr)
        self.assertEqual(run.call_count,1)

    def test_release_paginated_assets(self):
        rows = [{'id': x} for x in range(100)]
        client, run, sleep = self.client([gh_result(200,[{'id':1,'tag_name':'1.0.0','draft':False}]),
                                        gh_result(200,rows),gh_result(200,[{'id':100}])])
        self.assertEqual(len(client.release('1.0.0')['assets']),101)
        self.assertIn('page=2',run.call_args.args[0][-1])

    def test_asset_listing404_not_absent_release(self):
        client, run, sleep = self.client([gh_result(200,[{'id':1,'tag_name':'1.0.0','draft':False}]),gh_result(404)])
        with self.assertRaises(mirror.MirrorError) as caught:
            client.release('1.0.0')
        self.assertEqual(caught.exception.status,404)

    def test_write_preserves_status_stderr_and_no_clobber(self):
        client, run, sleep = self.client([subprocess.CompletedProcess([],1,'','gh: HTTP 502 upload incomplete')])
        with self.assertRaises(mirror.MirrorError) as caught:
            client.upload('1.0.0',Path('archive.tgz'))
        self.assertEqual(caught.exception.status,502)
        self.assertIn('upload incomplete',caught.exception.stderr)
        self.assertNotIn('--clobber',run.call_args.args[0])
        self.assertEqual(run.call_count,1)


class HttpTests(unittest.TestCase):
    url = 'https://vendor.example/file.tgz'

    def error(self, status, headers=None):
        return urllib.error.HTTPError(self.url,status,'failed',headers or {},io.BytesIO(b'diagnostic body'))

    def test_optional404_and_auth_error(self):
        for status in (401,403,404):
            opener = Mock(side_effect=self.error(status))
            client = mirror.Http(opener=opener,sleep=Mock())
            if status==404:
                self.assertEqual(client.get(self.url,limit=8,optional404=True).status,404)
            else:
                with self.assertRaises(mirror.MirrorError) as caught:
                    client.get(self.url,limit=8,optional404=True)
                self.assertEqual(caught.exception.status,status)
                self.assertIn('diagnostic body',caught.exception.stderr)
            self.assertEqual(opener.call_count,1)

    def test_retry502_429_and_transport_bounded(self):
        for status in (502,429):
            opener = Mock(side_effect=[self.error(status,{'Retry-After':'0'}) for _ in range(3)])
            with self.assertRaises(mirror.MirrorError):
                mirror.Http(opener=opener,sleep=Mock()).get(self.url,limit=10,optional404=True)
            self.assertEqual(opener.call_count,3)
        opener=Mock(side_effect=urllib.error.URLError('network down'))
        with self.assertRaises(mirror.MirrorError) as caught:
            mirror.Http(opener=opener,sleep=Mock()).get(self.url,limit=10)
        self.assertEqual(caught.exception.code,'E_TRANSPORT')
        self.assertEqual(opener.call_count,3)

    def test_http_length_stream_budget_and_truncation(self):
        for data,headers,code in [(b'1234',{},'E_BUDGET'),(b'12',{'Content-Length':'8'},'E_BUDGET'),
                                  (b'1',{'Content-Length':'2'},'E_TRUNCATED'),(b'1',{'Content-Length':'bad'},'E_BUDGET')]:
            with self.subTest(headers=headers):
                with self.assertRaises(mirror.MirrorError) as caught:
                    mirror.Http(opener=Mock(return_value=Response(data,headers))).get(self.url,limit=3)
                self.assertEqual(caught.exception.code,code)

    def test_http_valid_data_and_downgrade_redirect(self):
        client=mirror.Http(opener=Mock(return_value=Response(b'abc',{'Content-Length':'3'})))
        self.assertEqual(client.get(self.url,limit=3).data,b'abc')
        with self.assertRaises(mirror.MirrorError):
            mirror._Redirect().redirect_request(None,None,302,'redirect',{},'http://example.com/a')


class ToolingAndCliTests(unittest.TestCase):
    def test_pin_rejects_modified_or_extra_module(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            shutil.copytree(mirror.ROOT/'.riseon-tooling/tools',folder/'tools')
            path=folder/'tools/riseon/semver.py'
            original=path.read_bytes(); path.write_bytes(original+b'\n')
            with self.assertRaises(mirror.MirrorError): mirror.verify_tooling(folder)
            path.write_bytes(original)
            (folder/'tools/riseon/unpinned.py').write_bytes(b'')
            with self.assertRaises(mirror.MirrorError): mirror.verify_tooling(folder)

    def test_bootstrap_copy_verify_and_reject_modified_source(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            args=[sys.executable,'-B','bootstrap.py','--source',str(mirror.ROOT/'.riseon-tooling')]
            for destination in ('bundle', 'bundle'):
                result=subprocess.run([*args,'--tooling-dir',str(folder/destination)],cwd=mirror.ROOT,
                                      capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,0,result.stderr)
            mirror.verify_tooling(folder/'bundle')
            source=folder/'source'
            shutil.copytree(mirror.ROOT/'.riseon-tooling',source)
            (source/'tools/riseon/semver.py').write_bytes(b'bad')
            result=subprocess.run([sys.executable,'-B','bootstrap.py','--source',str(source),
                '--tooling-dir',str(folder/'bad')],cwd=mirror.ROOT,capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,1)
            self.assertIn('E_TOOLING_PIN',result.stderr)
            self.assertFalse((folder/'bad').exists())

    def test_script_entrypoint_doctor_uses_firebase_inventory_without_writes(self):
        script = """
import io, json, os, runpy, subprocess, sys
from unittest.mock import patch
class Response(io.BytesIO):
    status = 200
    headers = {}
def download(request, **kwargs):
    if request.full_url.endswith('/sources.json'):
        import mirror
        data = {'schemaVersion':1,'sources':[{'repository':'example/OfflineMirror','kind':'mirror',
                'packages':{'com.google.firebase.'+m:'.' for m in mirror.MODULES}}]}
        return Response(json.dumps(data).encode())
    assert request.full_url == 'https://firebase.google.com/support/release-notes/unity'
    return Response(b'<h2>Version 14.2.0 - November 19, 2026</h2><a href="/support/release-notes/archive/unity#7.2.0">Version 7.2.0 - Date</a>')
def command(args, **kwargs):
    assert args[:2] == ['gh','api'], 'doctor attempted a write'
    endpoint = args[-1]
    status = 200 if 'per_page=100&page=' in endpoint else 404
    data = ([{'tag_name':'v14.2.0','draft':False,'prerelease':False}]
            if 'firebase/firebase-unity-sdk' in endpoint else []) if status == 200 else {'message':'Not Found'}
    return subprocess.CompletedProcess(args, 0 if status == 200 else 1,
        'HTTP/2.0 '+str(status)+' Status\\nContent-Type: application/json\\n\\n'+json.dumps(data),'fixture status')
sys.argv = ['mirror.py','--doctor','--receipt',sys.argv[1],'--summary',sys.argv[2],
            '--checkpoint',sys.argv[1]+'.verified']
with patch('urllib.request.OpenerDirector.open',side_effect=download), patch('subprocess.run',side_effect=command):
    runpy.run_path('mirror.py',run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as temp:
            receipt = Path(temp)/'receipt.json'
            result = subprocess.run([sys.executable,'-B','-c',script,str(receipt),str(Path(temp)/'summary.md')],
                cwd=mirror.ROOT, env=dict(os.environ,GITHUB_REPOSITORY='example/OfflineMirror'),
                capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode, 1, result.stderr)
            data = json.loads(receipt.read_bytes())
            self.assertEqual(data['summary']['discovered'], 2 * len(mirror.MODULES), result.stderr)
            self.assertEqual(data['summary']['failed'], 2 * len(mirror.MODULES), result.stderr)
            self.assertTrue(all(row['error']['code']=='ASSET_MISSING' for row in data['packages']),result.stderr)
            self.assertEqual(data['mode'], 'doctor')

    def test_record_index_invalid_receipt_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            receipt=Path(temp)/'receipt.json'; receipt.write_bytes(b'corrupt receipt')
            result=subprocess.run([sys.executable,'-B','mirror.py','--receipt',str(receipt),
                '--record-index','INDEX_REQUESTED'],cwd=mirror.ROOT,capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,1)
            self.assertEqual(receipt.read_bytes(),b'corrupt receipt')

    def test_redaction_and_structured_error(self):
        with patch.dict(os.environ,{'GH_TOKEN':'fake-test-credential'}):
            error=mirror.MirrorError('E_GH_HTTP','fake-test-credential',stderr='Authorization: Bearer fake-test-credential',
                                    status=403,headers={'retry-after':'0','authorization':'secret'})
            payload=json.dumps(mirror.error_info(error))
            self.assertNotIn('fake-test-credential',payload)
            self.assertNotIn('secret',payload)
            self.assertIn('retry-after',payload)

    def test_fixture_cli_and_record_index(self):
        with tempfile.TemporaryDirectory() as temp:
            receipt=Path(temp)/'receipt.json'; summary=Path(temp)/'summary.md'
            args=['--receipt',str(receipt),'--summary',str(summary)]
            result=subprocess.run([sys.executable,'-B','examples/fixture_adapter.py',*args],cwd=mirror.ROOT,
                                  capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(receipt.read_bytes())['summary']['mirrored'],2)
            result=subprocess.run([sys.executable,'-B','mirror.py',*args,'--record-index','INDEX_REQUEST_FAILED'],cwd=mirror.ROOT,
                                  capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(receipt.read_bytes())['indexRequest'],'INDEX_REQUEST_FAILED')
            self.assertIn('INDEX_REQUEST_FAILED',summary.read_text())


class FirebaseTests(unittest.TestCase):
    def setUp(self):
        self.source = mirror
        self.http = Mock()
        self.http.get.return_value = mirror.ReadResult(
            b'<h2><a>Version 12.10.1 - June 26, 2025</a></h2><h2>Version 13.17.0 - September 17, 2026</h2>'
            b'<a href="/support/release-notes/archive/unity#12.10.1">Version 12.10.1 - Date</a>',
            self.source.RELEASE_NOTES, 200)
        self.api = Mock()
        self.api.api.return_value = [self.row('v14.2.0'), self.row('13.17.0'),
                                    self.row('v15.0.0-preview', prerelease=True), self.row('draft', draft=True)]

    @staticmethod
    def row(tag, **flags):
        return dict(tag_name=tag, draft=flags.get('draft', False), prerelease=flags.get('prerelease', False))

    def inventory(self):
        return list(self.source.packages(self.http, self.api, archive_limit=TOOLING[0].MAX_ARCHIVE_BYTES))

    def test_union_all_versions_and_all_modules(self):
        items = self.inventory()
        expected_modules = {
            'app', 'analytics', 'app-check', 'auth', 'crashlytics', 'database', 'dynamic-links',
            'firebaseai', 'firestore', 'functions', 'installations', 'instance-id', 'messaging',
            'remote-config', 'storage',
        }
        self.assertEqual(len(items), 45)
        self.assertEqual({p.version for p in items}, {'12.10.1', '13.17.0', '14.2.0'})
        self.assertEqual({(p.name, p.version) for p in items}, {
            ('com.google.firebase.' + module, version)
            for module in expected_modules for version in ('12.10.1', '13.17.0', '14.2.0')})
        self.assertEqual(self.http.get.call_count, 1)
        self.assertTrue(all(p.provenance.ref == p.version and p.provenance.sha is None for p in items))
        self.assertTrue(all(p.provenance.license == self.source.TERMS for p in items))

    def test_historical_modules_validate_and_mirror_original_bytes_with_current_modules(self):
        notes = (b'<h2>Version 12.10.1 - Date</h2>'
                 b'<a id="7.2.0" href="/support/release-notes/archive/unity#7.2.0">Version 7.2.0 - May 3, 2021</a>')
        self.api.api.return_value = [self.row('v14.2.0')]
        github = MemoryGitHub()
        originals = {}
        legacy = {'com.google.firebase.dynamic-links': '12.10.1',
                  'com.google.firebase.instance-id': '7.2.0'}

        def read(url, *, limit, optional404=False):
            if url == self.source.RELEASE_NOTES:
                return mirror.ReadResult(notes, url, 200)
            self.assertTrue(optional404)
            self.assertEqual(limit, TOOLING[0].MAX_ARCHIVE_BYTES)
            filename = url.rsplit('/', 1)[1]
            name, version = filename[:-4].rsplit('-', 1)
            self.assertEqual(url, f'https://dl.google.com/games/registry/unity/{name}/{filename}')
            if name in legacy and version != legacy[name]:
                return mirror.ReadResult(None, url, 404)
            data = archive_bytes(name, version, manifest={
                'name': name, 'version': version,
                'dependencies': {} if name == 'com.google.firebase.app' else {
                    'com.google.firebase.app': version}})
            originals[name, version] = data
            return mirror.ReadResult(data, url, 200)

        self.http.get.side_effect = read
        producer = mirror.Producer(TOOLING, github, MemoryHttp(github))
        with tempfile.TemporaryDirectory() as temp:
            receipt_path = Path(temp) / 'receipt.json'
            code = mirror.run(lambda: self.source.packages(self.http, self.api, archive_limit=TOOLING[0].MAX_ARCHIVE_BYTES), producer,
                              receipt_path, Path(temp) / 'summary.md', require_available=True)
            receipt = json.loads(receipt_path.read_bytes())
        self.assertEqual(code, 0)
        self.assertEqual(receipt['summary'], dict(discovered=45, existing=0, mirrored=41,
                                                **{'404': 4}, rejected=0, failed=0))
        for name, version in legacy.items():
            row = next(p for p in receipt['packages'] if (p['name'], p['version']) == (name, version))
            self.assertEqual(row['state'], 'mirrored')
            self.assertEqual(row['result']['digest'], 'sha256:' + hashlib.sha256(originals[name, version]).hexdigest())
        for (name, version), data in originals.items():
            url = f'https://github.com/{github.repository}/releases/download/{version}/{name}-{version}.tgz'
            self.assertEqual(github.blobs[url], data)
            with tarfile.open(fileobj=io.BytesIO(github.blobs[url])) as archive:
                manifest = json.load(archive.extractfile('package/package.json'))
            self.assertEqual((manifest['name'], manifest['version']), (name, version))
            self.assertEqual(manifest['dependencies'], {} if name == 'com.google.firebase.app' else {
                'com.google.firebase.app': version})
        self.assertEqual(len(self.http.get.call_args_list), 46)

    def test_new_module_uses_same_fanout_without_latest_filter(self):
        with patch.object(self.source, 'MODULES', (*self.source.MODULES, 'new-module')):
            items = self.inventory()
        self.assertEqual(sum(p.name.endswith('.new-module') for p in items), 3)
        self.assertTrue(any(p.name.endswith('.new-module') and p.version == '12.10.1' for p in items))

    def test_release_notes_schema_empty_malformed_and_invalid_utf8(self):
        for data in (b'<html>login</html>', b'Version 14.2.0', b'<h2>Version 14.2.0 - Date',
                     b'<h2>Version 014.2.0 - Date</h2>', b'<h2>Version 15.x - Date</h2>', b'\xff'):
            with self.subTest(data=data), self.assertRaises(mirror.MirrorError) as caught:
                self.source.note_versions(data)
            self.assertEqual(caught.exception.code, 'E_SOURCE_SCHEMA')

    def test_saved_google_inventory_contains_all_148_snapshot_versions(self):
        fixture = Path(__file__).parent / 'fixtures/firebase-release-notes.html'
        data = fixture.read_bytes()
        snapshot = json.loads(fixture.with_suffix('.json').read_bytes())
        self.assertEqual(hashlib.sha256(data).hexdigest(), snapshot['sha256'])
        expected = set(snapshot['headings']) | set(snapshot['archived'])
        self.assertEqual((len(snapshot['headings']), len(snapshot['archived']), len(expected)), (40, 108, 148))
        self.assertEqual(self.source.note_versions(data), expected)
        self.http.get.return_value = mirror.ReadResult(data, self.source.RELEASE_NOTES, 200)
        self.api.api.return_value = [self.row('v14.2.0')]
        actual = self.source.versions(self.http, self.api)
        self.assertEqual(actual, sorted(expected, key=lambda v: tuple(map(int, v.split('.')))))
        self.assertTrue(set(snapshot['missingBefore']).issubset(actual))
        self.assertEqual(len(snapshot['missingBefore']), 82)
        self.assertIn('7.2.0', actual)
        self.http.get.assert_called_once_with(self.source.RELEASE_NOTES, limit=self.source.MAX_SOURCE_BYTES)

    def test_archive_relative_absolute_and_duplicate_links_union_with_github(self):
        prefix = '<h2>Version 14.2.0 - Date</h2>'
        links = [
            '/support/release-notes/archive/unity#7.2.0',
            'archive/unity#7.2.0',
            'https://firebase.google.com/support/release-notes/archive/unity#7.2.0',
            '//firebase.google.com/support/release-notes/archive/unity#7.2.0',
        ]
        data = (prefix + ''.join(f'<li><a id="7.2.0" href="{url}"><span>Version 7.2.0</span> - May 3, 2021</a></li>'
                                 for url in links)).encode()
        self.http.get.return_value = mirror.ReadResult(data, self.source.RELEASE_NOTES, 200)
        self.api.api.return_value = [self.row('v14.2.0'), self.row('v7.2.0'), self.row('v15.0.0')]
        self.assertEqual(self.source.versions(self.http, self.api), ['7.2.0', '14.2.0', '15.0.0'])

    def test_archive_links_reject_wrong_origin_path_fragment_or_version(self):
        valid = '/support/release-notes/archive/unity#7.2.0'
        urls = [
            'https://evil.example' + valid,
            'https://firebase.google.com.evil.example' + valid,
            'https://user@firebase.google.com' + valid,
            'https://firebase.google.com:443' + valid,
            'http://firebase.google.com' + valid,
            '/support/release-notes/archive/android#7.2.0',
            valid + '?bad', valid.replace('#', '?hl=en#'),
            valid.replace('7.2.0', '07.2.0'), valid.replace('7.2.0', '7.2.0-preview'),
            valid.replace('7.2.0', '7.2'), valid.replace('7.2.0', '7.2.1'),
            valid.replace('7.2.0', '%37.2.0'), valid.replace('7.2.0', ''), '',
        ]
        prefix = '<h2>Version 14.2.0 - Date</h2>'
        for url in urls:
            with self.subTest(url=url), self.assertRaises(mirror.MirrorError) as caught:
                self.source.note_versions((prefix + f'<a href="{url}">Version 7.2.0 - Date</a>').encode())
            self.assertEqual(caught.exception.code, 'E_SOURCE_SCHEMA')
        for link in (
            f'<a id="7.2.1" href="{valid}">Version 7.2.0 - Date</a>',
            f'<a href="{valid}">Version 7.2.0</a>',
            f'<a href="{valid}">changed inventory text</a>',
            f'<a href="{valid}">Version 7.2.0 - Date',
            f'<a href="{valid}"><a>Version 7.2.0 - Date</a></a>',
        ):
            with self.subTest(link=link), self.assertRaises(mirror.MirrorError) as caught:
                self.source.note_versions((prefix + link).encode())
            self.assertEqual(caught.exception.code, 'E_SOURCE_SCHEMA')

    def test_archive_inventory_loss_aborts_before_github_or_writes(self):
        for data in (b'<h2>Version 14.2.0 - Date</h2>',
                     b'<h2>Version 14.2.0 - Date</h2><a href="/support/release-notes/archive/unity">archive</a>'):
            self.http.get.return_value = mirror.ReadResult(data, self.source.RELEASE_NOTES, 200)
            github = MemoryGitHub()
            producer = mirror.Producer(TOOLING, github, MemoryHttp(github))
            with tempfile.TemporaryDirectory() as temp, patch('sys.stderr', new_callable=io.StringIO):
                code = mirror.run(lambda: self.inventory(), producer, Path(temp)/'receipt.json', Path(temp)/'summary.md')
                receipt = json.loads((Path(temp)/'receipt.json').read_bytes())
            self.assertEqual(code, 1)
            self.assertEqual(receipt['errors'][0]['code'], 'E_SOURCE_SCHEMA')
            self.assertEqual(github.writes, [])
            self.api.api.assert_not_called()

    def test_archived_720_doctor_and_dry_run_use_production_discovery(self):
        notes = (b'<h2>Version 14.2.0 - Date</h2>'
                 b'<a href="/support/release-notes/archive/unity#7.2.0">Version 7.2.0 - May 3, 2021</a>')
        self.api.api.return_value = [self.row('v14.2.0')]
        legacy_name = 'com.google.firebase.instance-id'
        data = archive_bytes(legacy_name, '7.2.0')
        for mode in ('doctor', 'dry-run'):
            with self.subTest(mode=mode):
                github = MemoryGitHub()
                upstream_reads = []
                def read(url, *, limit, optional404=False):
                    if url == self.source.RELEASE_NOTES:
                        return mirror.ReadResult(notes, url, 200)
                    self.assertTrue(optional404)
                    upstream_reads.append(url)
                    available = url.endswith('/com.google.firebase.instance-id-7.2.0.tgz')
                    return mirror.ReadResult(data if available else None, url, 200 if available else 404)
                self.http.get.side_effect = read
                if mode == 'doctor':
                    item = next(p for p in self.inventory() if (p.name, p.version) == (legacy_name, '7.2.0'))
                    seed(github, item)
                    upstream_reads.clear()
                producer = mirror.Producer(TOOLING, github, MemoryHttp(github))
                producer.mode = mode
                with tempfile.TemporaryDirectory() as temp, patch('sys.stderr', new_callable=io.StringIO):
                    code = mirror.run(lambda: self.inventory(), producer, Path(temp)/'receipt.json', Path(temp)/'summary.md',
                                      require_available=True)
                    receipt = json.loads((Path(temp)/'receipt.json').read_bytes())
                self.assertEqual(receipt['summary']['discovered'], 30)
                row = next(p for p in receipt['packages'] if (p['name'], p['version']) == (legacy_name, '7.2.0'))
                self.assertEqual(row['state'], 'existing' if mode == 'doctor' else 'validated')
                self.assertEqual(row['result']['digest'], 'sha256:' + hashlib.sha256(data).hexdigest())
                self.assertEqual(code, 1 if mode == 'doctor' else 0)
                self.assertEqual(len(upstream_reads), 0 if mode == 'doctor' else 30)
                self.assertEqual(github.writes, [])

    def test_github_schema_empty_and_changed_flags(self):
        for rows in ([], {}, [None], [{'tag_name':'v14.2.0'}], [self.row('vv14.2.0')],
                     [dict(tag_name='v14.2.0', draft='false', prerelease=False)]):
            self.api.api.return_value = rows
            with self.subTest(rows=rows), self.assertRaises(mirror.MirrorError):
                self.inventory()

    def test_pagination_retains_older_versions_and_deduplicates(self):
        self.api.api.side_effect = [[self.row(f'8.0.{i}') for i in range(100)], [self.row('v7.0.0')]]
        items = self.inventory()
        self.assertEqual(len({p.version for p in items}), 103)
        self.assertIn('page=2', self.api.api.call_args.args[0])

    def test_pagination_budget_fails(self):
        self.api.api.return_value = [self.row(f'8.0.{i}') for i in range(100)]
        with self.assertRaises(mirror.MirrorError) as caught:
            self.inventory()
        self.assertEqual(caught.exception.code, 'E_BUDGET')
        self.assertEqual(self.api.api.call_count, 101)

    def test_auth_and_source_failure_abort_before_any_write(self):
        github = MemoryGitHub()
        producer = mirror.Producer(TOOLING, github, MemoryHttp(github))
        with tempfile.TemporaryDirectory() as temp:
            for location in ('notes', 'api'):
                self.setUp()
                error = mirror.MirrorError('E_GH_HTTP', 'HTTP 403 forbidden', status=403, stderr='denied')
                if location == 'notes': self.http.get.side_effect = error
                else: self.api.api.side_effect = error
                with patch('sys.stderr', new_callable=io.StringIO):
                    code = mirror.run(lambda: self.source.packages(self.http, self.api, archive_limit=TOOLING[0].MAX_ARCHIVE_BYTES), producer,
                                      Path(temp)/'receipt.json', Path(temp)/'summary.md', require_available=True)
                receipt = json.loads((Path(temp)/'receipt.json').read_bytes())
                self.assertEqual(code, 1)
                self.assertEqual(receipt['errors'][0]['status'], 403)
                self.assertEqual(github.writes, [])

    def test_lazy_callback_binds_each_url_and_returns_original_bytes(self):
        items = self.inventory()
        for item in (items[0], items[-1]):
            original = archive_bytes(item.name, item.version)
            self.http.get.return_value = mirror.ReadResult(original, item.provenance.url, 200)
            result = item.read()
            self.assertIs(result.data, original)
            self.assertEqual(self.http.get.call_args.args[0], item.provenance.url)
            self.assertTrue(self.http.get.call_args.kwargs['optional404'])

    def scenario(self, outcome):
        items = self.inventory()[:3]
        github = MemoryGitHub()
        for item in items:
            url = item.provenance.url
            github.blobs[url] = archive_bytes(item.name, item.version)
        class SourceHttp(MemoryHttp):
            def get(inner, url, **kwargs):
                if url in outcome:
                    value = outcome[url]
                    if isinstance(value, Exception): raise value
                    return mirror.ReadResult(value, url, 404 if value is None else 200)
                return super().get(url, **kwargs)
        http = SourceHttp(github)
        items = [replace(item, read=lambda url=item.provenance.url: http.get(url, limit=64*1024*1024)) for item in items]
        producer = mirror.Producer(TOOLING, github, http)
        with tempfile.TemporaryDirectory() as temp, patch('sys.stderr', new_callable=io.StringIO):
            code = mirror.run(lambda: iter(items), producer, Path(temp)/'receipt.json',
                              Path(temp)/'summary.md', require_available=True)
            receipt = json.loads((Path(temp)/'receipt.json').read_bytes())
        return code, receipt, github, items

    def test_one_module_404_keeps_other_modules_and_exact_tgz_hash(self):
        unavailable = self.inventory()[1].provenance.url
        code, receipt, github, items = self.scenario({unavailable:None})
        self.assertEqual(code, 0)
        self.assertEqual(receipt['summary']['404'], 1)
        self.assertEqual(receipt['summary']['mirrored'], 2)
        for item in (items[0], items[2]):
            filename = f'{item.name}-{item.version}.tgz'
            target = f'https://github.com/{github.repository}/releases/download/{item.version}/{filename}'
            self.assertEqual(hashlib.sha256(github.blobs[target]).digest(),
                             hashlib.sha256(github.blobs[item.provenance.url]).digest())

    def test_all_404_is_failed_with_receipt_and_no_empty_release(self):
        code, receipt, github, items = self.scenario({p.provenance.url:None for p in self.inventory()[:3]})
        self.assertEqual(code, 1)
        self.assertTrue(receipt['partial'])
        self.assertEqual(receipt['summary']['404'], 3)
        self.assertEqual(receipt['errors'][0]['code'], 'E_SOURCE_UNAVAILABLE')
        self.assertEqual(github.writes, [])

    def test_bad_module_archive_and_auth_keep_partial_red(self):
        url = self.inventory()[1].provenance.url
        for value, state in ((b'broken', 'rejected'), (mirror.MirrorError('E_HTTP','denied',status=401), 'failed')):
            code, receipt, github, items = self.scenario({url:value})
            self.assertEqual(code, 1)
            self.assertEqual(receipt['summary'][state], 1)
            self.assertEqual(receipt['summary']['mirrored'], 2)
            self.assertEqual(len([w for w in github.writes if w[0]=='upload']), 2)

    def test_invalid_module_inventory_aborts(self):
        for modules in ((), ('app','app'), ('../escape',)):
            with patch.object(self.source,'MODULES',modules), self.assertRaises(mirror.MirrorError):
                self.inventory()



class ResumeAndQuotaTests(unittest.TestCase):
    """Exercise persisted verification and request budgets with real producer paths."""
    run_inventory = ContractTests.run_inventory
    assert_error = ContractTests.assert_error

    def setUp(self):
        ContractTests.setUp(self)
        self.checkpoint_path = Path(self.folder.name) / 'verified.json'
        self.checkpoint = mirror.VerifiedCheckpoint(self.checkpoint_path, self.github.repository)
        self.producer.checkpoint = self.checkpoint

    def test_checkpoint_resume_skips_verified_bytes_but_doctor_downloads(self):
        item = package()
        self.producer.publish(item)
        resumed = mirror.Producer(TOOLING, self.github, Mock(), checkpoint=
            mirror.VerifiedCheckpoint(self.checkpoint_path, self.github.repository))
        state, info = resumed.publish(replace(item, read=Mock(side_effect=AssertionError('source'))))
        self.assertEqual(state, 'existing')
        self.assertTrue(info['checkpointVerified'])
        resumed.http.get.assert_not_called()
        resumed.mode = 'doctor'
        resumed.http = Mock(wraps=MemoryHttp(self.github))
        self.assertEqual(resumed.publish(item)[0], 'existing')
        resumed.http.get.assert_called_once()

    def test_changed_checkpoint_asset_is_rejected_before_download_or_write(self):
        item = package()
        self.producer.publish(item)
        asset = self.github.release(item.version)['assets'][0]
        for key, value in [('id', 777), ('size', asset['size']+1), ('digest', 'sha256:'+'0'*64),
                           ('updated_at', 'changed')]:
            original = dict(asset)
            asset[key] = value
            self.github.writes.clear()
            self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))
            self.assertEqual(self.github.writes, [])
            asset.clear(); asset.update(original)
        self.github.releases[item.version]['id'] += 100
        self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))

    def test_missing_checkpoint_asset_or_release_never_recreated(self):
        item = package()
        self.producer.publish(item)
        release = self.github.releases[item.version]
        self.github.writes.clear()
        asset = release['assets'].pop()
        self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))
        release['assets'].append(asset)
        del self.github.releases[item.version]
        self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))
        self.assertEqual(self.github.writes, [])

    def test_checkpoint_without_api_digest_always_downloads_and_checks_bytes(self):
        item = replace(package(), provenance=replace(package().provenance, digest=None))
        seed(self.github, item)
        asset = self.github.release(item.version)['assets'][0]
        asset['digest'] = None
        self.producer.http = Mock(wraps=MemoryHttp(self.github))
        self.producer.publish(item)
        self.producer.publish(item)
        self.assertEqual(self.producer.http.get.call_count, 2)
        original = self.github.blobs[asset['browser_download_url']]
        changed = original[:4] + b'\x01' + original[5:]
        self.github.blobs[asset['browser_download_url']] = changed
        self.assertEqual(len(changed), asset['size'])
        self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))

    def test_invalid_checkpoint_and_scope_fail_closed(self):
        for data in (b'bad', b'[]', b'{"schemaVersion":1,"verified":[]}'):
            self.checkpoint_path.write_bytes(data)
            self.assert_error('E_CHECKPOINT', lambda: mirror.VerifiedCheckpoint(
                self.checkpoint_path, self.github.repository))
        self.checkpoint_path.unlink()
        self.producer.publish(package())
        self.assert_error('E_CHECKPOINT', lambda: mirror.VerifiedCheckpoint(
            self.checkpoint_path, 'another/Mirror'))

    def test_reconciled_failure_must_match_upstream_before_checkpoint(self):
        item = replace(package(), provenance=replace(package().provenance, digest=None))
        upload = self.github.upload
        def changed(version, path):
            path.write_bytes(archive_bytes(extra={'different': b'bytes'}))
            upload(version, path)
        self.github.upload = changed
        self.assert_error('E_IMMUTABLE', lambda: self.producer.publish(item))
        self.assertFalse(self.checkpoint_path.exists())

    def test_primary_secondary_rate_and_success_remaining_zero_latch(self):
        for status, headers in [(403, {'X-RateLimit-Remaining':'0', 'X-RateLimit-Reset':'12345'}),
                                (403, {'Retry-After':'20'}), (429, {'Retry-After':'2'})]:
            command = Mock(return_value=gh_result(status, headers=headers))
            client = mirror.GitHub('example/Mirror', run=command, sleep=Mock())
            error = self.assert_error('E_GH_RATE_LIMIT', lambda: client.api('endpoint'))
            self.assertEqual(error.headers, {k.lower():v for k,v in headers.items()})
            self.assert_error('E_GH_RATE_LIMIT', lambda: client.api('another'))
            self.assert_error('E_GH_RATE_LIMIT', lambda: client.upload('1.0.0', Path('x')))
            command.assert_called_once()
            client.sleep.assert_not_called()
        command = Mock(return_value=gh_result(200, [], headers={
            'X-RateLimit-Remaining':'0', 'X-RateLimit-Reset':'12345'}))
        client = mirror.GitHub('example/Mirror', run=command)
        self.assertEqual(client.api('endpoint'), [])
        error = self.assert_error('E_GH_RATE_LIMIT', lambda: client.api('another'))
        self.assertIn('12345', str(error))
        command.assert_called_once()
        client.releases = {}
        self.assert_error('E_GH_RATE_LIMIT', lambda: client.release('1.0.0'))
        command.assert_called_once()

    def test_quota_stops_inventory_and_next_run_resumes_verified_prefix(self):
        first, second, third = package(), package('com.example.two'), package('com.example.three')
        original = self.github.release
        def release(version, **kwargs):
            if self.checkpoint_path.exists():
                raise mirror.MirrorError('E_GH_RATE_LIMIT', 'quota reset=12345', status=403,
                                         headers={'x-ratelimit-reset':'12345'})
            return original(version, **kwargs)
        self.github.release = Mock(side_effect=release)
        code, receipt = self.run_inventory([first, second, third])
        self.assertEqual(code, 1)
        self.assertEqual(receipt['summary']['mirrored'], 1)
        self.assertEqual(receipt['summary']['failed'], 1)
        self.assertEqual(receipt['unprocessed'], 1)
        calls = self.github.release.call_count
        self.github.release = original
        self.producer.checkpoint = mirror.VerifiedCheckpoint(self.checkpoint_path, self.github.repository)
        first = replace(first, read=Mock(side_effect=AssertionError('verified upstream')))
        self.producer.http = Mock(wraps=MemoryHttp(self.github))
        code, receipt = self.run_inventory([first, second, third])
        self.assertEqual(code, 0)
        self.assertEqual(receipt['summary']['existing'], 1)
        self.assertEqual(receipt['summary']['mirrored'], 2)
        self.assertTrue(receipt['packages'][0]['result']['checkpointVerified'])
        self.assertEqual(self.producer.http.get.call_count, 2)
        self.assertEqual(calls, 4)

    def test_write_403_or_429_aborts_without_reconciliation_or_later_writes(self):
        for status in (403, 429):
            self.github = MemoryGitHub()
            self.producer = mirror.Producer(TOOLING, self.github, MemoryHttp(self.github))
            self.github.create = Mock(side_effect=mirror.MirrorError('E_GH_WRITE', 'denied', status=status))
            self.github.release = Mock(return_value=None)
            code, receipt = self.run_inventory([package(), package('com.example.two')])
            self.assertEqual(code, 1)
            self.assertEqual(receipt['unprocessed'], 1)
            self.github.create.assert_called_once()
            self.github.release.assert_called_once()

    def test_full_148_by_15_inventory_uses_92_gets_under_cap_1000(self):
        versions = [f'1.0.{i}' for i in range(148)]
        releases = [{'id':i+1, 'tag_name':v, 'draft':False} for i,v in enumerate(versions[:91])]
        calls = []
        def command(args, **kwargs):
            calls.append(args[-1])
            self.assertLessEqual(len(calls), 1000)
            if '/assets?' in args[-1]:
                return gh_result(200, [])
            self.assertIn('/releases?per_page=100&page=1', args[-1])
            return gh_result(200, releases)
        client = mirror.GitHub('example/Mirror', run=command)
        for version in versions:
            for module in mirror.MODULES:
                release = client.release(version)
                self.assertEqual(release is not None, version in versions[:91])
        self.assertEqual(len(calls), 92)

    def test_real_github_adapter_updates_cache_after_create_and_upload(self):
        for ambiguous in (False, True):
            service = MemoryGitHub()
            calls = []
            def command(args, **kwargs):
                calls.append(args)
                if args[1] == 'api':
                    endpoint = args[-1]
                    if '/releases/tags/' in endpoint:
                        row = service.release(endpoint.rsplit('/',1)[1])
                        return gh_result(200 if row else 404, row)
                    if '/assets?' in endpoint:
                        identity = int(endpoint.split('/releases/')[1].split('/')[0])
                        release = next(row for row in service.releases.values() if row['id'] == identity)
                        return gh_result(200, release['assets'])
                    self.assertIn('/releases?per_page=100&page=1', endpoint)
                    return gh_result(200, list(service.releases.values()))
                if args[2] == 'create':
                    service.create(package(version=args[3]))
                else:
                    self.assertEqual(args[2], 'upload')
                    service.upload(args[3], Path(args[4]))
                    if ambiguous:
                        return subprocess.CompletedProcess(args, 1, '', 'HTTP 502 response lost')
                return subprocess.CompletedProcess(args, 0, '', '')
            client = mirror.GitHub(service.repository, run=command)
            producer = mirror.Producer(TOOLING, client, MemoryHttp(service))
            first, second = package(), package('com.example.two')
            self.assertEqual(producer.publish(first)[0], 'mirrored')
            self.assertEqual(producer.publish(second)[0], 'mirrored')
            self.assertEqual(len(client.release(first.version)['assets']), 2)
            self.assertEqual(len(calls), 10)
            self.assertEqual(producer.publish(first)[0], 'existing')
            self.assertEqual(len(calls), 10)
            self.assertEqual([row[0] for row in service.writes], ['create','upload','upload'])

    def test_release_inventory_and_assets_paginate_once_and_refresh_after_write(self):
        releases = [{'id':i+1, 'tag_name':f'1.0.{i}', 'draft':False} for i in range(100)]
        command = Mock(side_effect=[gh_result(200, releases), gh_result(200, []),
            gh_result(200, [{'id':i} for i in range(100)]), gh_result(200, [{'id':100}]),
            gh_result(200, {'id':1,'tag_name':'1.0.0','draft':False}), gh_result(200, [{'id':101}])])
        client = mirror.GitHub('example/Mirror', run=command)
        self.assertEqual(len(client.release('1.0.0')['assets']), 101)
        self.assertEqual(len(client.release('1.0.0')['assets']), 101)
        self.assertIsNone(client.release('2.0.0'))
        self.assertEqual(command.call_count, 4)
        self.assertEqual(client.release('1.0.0', refresh=True)['assets'], [{'id':101}])
        self.assertEqual(client.release('1.0.0')['assets'], [{'id':101}])
        self.assertEqual(command.call_count, 6)


class OwnershipPreflightTests(unittest.TestCase):
    repository = 'riseongamestudio/FirebaseMirror'

    def mapping(self):
        return {'schemaVersion':1, 'sources':[{'repository':self.repository, 'kind':'mirror',
                'packages':{'com.google.firebase.'+m:'.' for m in mirror.MODULES}}]}

    def check(self, data, inventory=()):
        http = Mock()
        http.get.return_value = mirror.ReadResult(json.dumps(data).encode(), mirror.SOURCES_URL, 200)
        return mirror.ownership_preflight(http, self.repository, inventory, TOOLING[0])

    def test_all_15_module_handoff_and_unknown_wrong_duplicate_fail(self):
        self.assertEqual(self.check(self.mapping())['modules'], 15)
        for mode in ('legacy', 'unknown', 'wrong', 'duplicate'):
            mapping = self.mapping()
            inventory = []
            if mode == 'legacy':
                del mapping['sources'][0]['packages']['com.google.firebase.instance-id']
            if mode == 'unknown':
                inventory = [package('com.google.firebase.unknown')]
            if mode == 'wrong':
                mapping['sources'][0]['repository'] = 'another/Mirror'
            if mode == 'duplicate':
                mapping['sources'].append({'repository':'another/Mirror','kind':'mirror',
                    'packages':{'com.google.firebase.app':'.'}})
            with self.subTest(mode=mode), self.assertRaises(mirror.MirrorError) as caught:
                self.check(mapping, inventory)
            self.assertEqual(caught.exception.code, 'E_OWNERSHIP')

    def test_failed_preflight_prevents_all_writes_and_source_downloads(self):
        github = MemoryGitHub()
        item = package()
        read = Mock(wraps=item.read)
        producer = mirror.Producer(TOOLING, github, MemoryHttp(github))
        with tempfile.TemporaryDirectory() as temp, patch('sys.stderr', new_callable=io.StringIO):
            receipt = Path(temp)/'receipt.json'
            code = mirror.run(lambda: [replace(item,read=read)], producer, receipt, Path(temp)/'summary.md',
                              preflight=lambda inventory: self.check(self.mapping(), inventory))
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(receipt.read_bytes())['errors'][0]['code'], 'E_OWNERSHIP')
        read.assert_not_called()
        self.assertEqual(github.writes, [])

if __name__ == '__main__':
    try:
        unittest.main()
    except Exception as error:
        print(mirror.redact(error),file=sys.stderr)
        sys.exit(1)
