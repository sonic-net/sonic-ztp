'''
Unit tests for the graphservice plugin.

/etc/sonic is redirected to a temporary directory, downloads are served from
a dict instead of curl and SONiC commands are recorded instead of executed,
so no switch or network is required. Like the other plugin tests, the plugin
is imported from getCfg('plugins-dir').
'''

import sys
import os
import json
import shutil
import pytest
from unittest.mock import patch

from ztp.ZTPLib import getCfg
from .testlib import createPySymlink
sys.path.append(getCfg('plugins-dir'))
createPySymlink(getCfg('plugins-dir') + '/graphservice')
import graphservice  # noqa: E402

MINIGRAPH_URL = 'http://ztp-server/minigraph.xml'
ACL_URL = 'http://ztp-server/acl.json'
LOAD_MINIGRAPH = 'config load_minigraph -y'
SAVE_CONFIG = 'config save -y'


class TestClass(object):

    '''!
    This class allow to define unit tests for the graphservice plugin
    '''

    def __read_file(self, fname):
        if not os.path.isfile(fname):
            return None
        with open(fname, 'r') as f:
            return f.read()

    def __write_file(self, fname, data):
        with open(fname, 'w') as f:
            f.write(data)

    def __run(self, tmpdir, section, remote_files, local_files):
        '''!
        Run graphservice main() for the given section data.

        @param remote_files (dict) URL -> content served by the download; a missing URL fails with error 20
        @param local_files (dict) file name -> content present in /etc/sonic before the run
        @return (exit code, commands run, acl.json content seen by load_minigraph, /etc/sonic content after
                the run, logger mock)
        '''
        sonic_dir = str(tmpdir.mkdir('etc_sonic'))

        def local(path):
            if path.startswith('/etc/sonic/'):
                return os.path.join(sonic_dir, path[len('/etc/sonic/'):])
            return path

        for name, data in local_files.items():
            self.__write_file(os.path.join(sonic_dir, name), data)
        input_file = tmpdir.join('input.json')
        input_file.write(json.dumps({'graphservice': section}))

        commands = []
        acl_at_load = []

        # Same contract as Downloader.getUrl(): remove the destination file on error
        def fake_download(url_obj, destination=None):
            dst = local(destination)
            data = remote_files.get(url_obj.getSource())
            if data is None:
                if os.path.isfile(dst):
                    os.remove(dst)
                return (20, None)
            self.__write_file(dst, data)
            return (0, destination)

        def fake_run(cmd, capture_stdout=True, use_shell=False):
            commands.append(cmd)
            if cmd == LOAD_MINIGRAPH:
                acl_at_load.append(self.__read_file(local('/etc/sonic/acl.json')))
            return 0

        isfile = os.path.isfile
        move = shutil.move
        copyfile = shutil.copyfile

        def local_isfile(path):
            return isfile(local(path))

        def local_move(src, dst, **kwargs):
            return move(local(src), local(dst), **kwargs)

        def local_copyfile(src, dst, **kwargs):
            return copyfile(local(src), local(dst), **kwargs)

        with patch.object(sys, 'argv', ['graphservice', str(input_file)]), \
                patch.object(graphservice.URL, 'download', fake_download), \
                patch('graphservice.runCommand', side_effect=fake_run), \
                patch('graphservice.updateActivity'), \
                patch('graphservice.logger') as mock_logger, \
                patch('graphservice.os.path.isfile', side_effect=local_isfile), \
                patch('graphservice.shutil.move', side_effect=local_move), \
                patch('graphservice.shutil.copyfile', side_effect=local_copyfile):
            with pytest.raises(SystemExit) as pytest_wrapped_e:
                graphservice.main()

        files = {name: self.__read_file(os.path.join(sonic_dir, name)) for name in os.listdir(sonic_dir)}
        return (pytest_wrapped_e.value.code, commands, acl_at_load, files, mock_logger)

    def __section(self, minigraph=True, acl=True):
        section = {}
        if minigraph:
            section['minigraph-url'] = {'url': MINIGRAPH_URL}
        if acl:
            section['acl-url'] = {'url': ACL_URL}
        return section

    def test_acl_url_replaces_acl_json(self, tmpdir):
        '''!
        Test case with minigraph-url and acl-url, and an existing acl.json:
        verify that the downloaded acl.json is in place when the minigraph is loaded,
        and that the previous acl.json is kept as acl.json.old
        '''
        (rc, commands, acl_at_load, files, log) = self.__run(
            tmpdir, self.__section(),
            {MINIGRAPH_URL: 'new-minigraph', ACL_URL: 'new-acl'},
            {'minigraph.xml': 'old-minigraph', 'acl.json': 'old-acl'})
        assert rc == 0, log.error.call_args_list
        assert commands == [LOAD_MINIGRAPH, SAVE_CONFIG]
        assert acl_at_load == ['new-acl']
        assert files == {'minigraph.xml': 'new-minigraph', 'minigraph.old': 'old-minigraph',
                         'acl.json': 'new-acl', 'acl.json.old': 'old-acl'}

    def test_acl_url_no_existing_acl_json(self, tmpdir):
        '''!
        Test case with minigraph-url and acl-url, and no acl.json on the device:
        verify that the ACL is downloaded to acl.json and the minigraph is loaded
        '''
        (rc, commands, acl_at_load, files, log) = self.__run(
            tmpdir, self.__section(),
            {MINIGRAPH_URL: 'new-minigraph', ACL_URL: 'new-acl'},
            {})
        assert rc == 0, log.error.call_args_list
        assert commands == [LOAD_MINIGRAPH, SAVE_CONFIG]
        assert acl_at_load == ['new-acl']
        assert files == {'minigraph.xml': 'new-minigraph', 'acl.json': 'new-acl'}

    def test_acl_url_existing_acl_json_old(self, tmpdir):
        '''!
        Test case with minigraph-url and acl-url, when acl.json.old is left from an earlier run:
        verify that the ACL is downloaded to acl.json (not to acl.json.old)
        and that acl.json.old is replaced by the previous acl.json
        '''
        (rc, commands, acl_at_load, files, log) = self.__run(
            tmpdir, self.__section(),
            {MINIGRAPH_URL: 'new-minigraph', ACL_URL: 'new-acl'},
            {'acl.json': 'old-acl', 'acl.json.old': 'older-acl'})
        assert rc == 0, log.error.call_args_list
        assert commands == [LOAD_MINIGRAPH, SAVE_CONFIG]
        assert acl_at_load == ['new-acl']
        assert files == {'minigraph.xml': 'new-minigraph', 'acl.json': 'new-acl', 'acl.json.old': 'old-acl'}

    @pytest.mark.parametrize('local_files', [
        {'acl.json': 'old-acl'},
        {'acl.json': 'old-acl', 'acl.json.old': 'older-acl'},
    ], ids=['no-backup', 'stale-backup'])
    def test_acl_url_download_failure(self, tmpdir, local_files):
        '''!
        Test case when the acl.json download fails, with and without acl.json.old from an earlier run:
        verify that the previous acl.json is restored before the minigraph is loaded
        and that the error is logged with the source URL
        '''
        (rc, commands, acl_at_load, files, log) = self.__run(
            tmpdir, self.__section(),
            {MINIGRAPH_URL: 'new-minigraph'},
            local_files)
        assert rc == 0, log.error.call_args_list
        assert commands == [LOAD_MINIGRAPH, SAVE_CONFIG]
        assert acl_at_load == ['old-acl']
        assert files == {'minigraph.xml': 'new-minigraph', 'acl.json': 'old-acl', 'acl.json.old': 'old-acl'}
        log.error.assert_called_once_with(
            'graphservice: Failed to download acl.json from \'%s\', error(20).' % ACL_URL)

    def test_acl_url_download_failure_no_existing_acl_json(self, tmpdir):
        '''!
        Test case when the acl.json download fails and there is no acl.json on the device:
        verify that the minigraph is still loaded, without an acl.json
        '''
        (rc, commands, acl_at_load, files, log) = self.__run(
            tmpdir, self.__section(),
            {MINIGRAPH_URL: 'new-minigraph'},
            {})
        assert rc == 0, log.error.call_args_list
        assert commands == [LOAD_MINIGRAPH, SAVE_CONFIG]
        assert acl_at_load == [None]
        assert files == {'minigraph.xml': 'new-minigraph'}

    def test_acl_url_without_minigraph_url(self, tmpdir):
        '''!
        Test case with acl-url but no minigraph-url:
        verify that acl-url is ignored, acl.json is not changed and no command is run
        '''
        (rc, commands, acl_at_load, files, log) = self.__run(
            tmpdir, self.__section(minigraph=False),
            {MINIGRAPH_URL: 'new-minigraph', ACL_URL: 'new-acl'},
            {'acl.json': 'old-acl'})
        assert rc == 0, log.error.call_args_list
        assert commands == []
        assert files == {'acl.json': 'old-acl'}
