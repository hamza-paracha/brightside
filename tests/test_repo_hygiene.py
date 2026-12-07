import argparse
import configparser
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from urllib.parse import unquote, urlsplit

import httpx
import pytest

from brightside_mcp import cli, runtime, setup
from brightside_mcp.config import Config


ROOT = Path(__file__).resolve().parents[1]
INLINE_LINK = re.compile(r'\[[^\]\n]*\]\(\s*(<[^>\n]+>|(?:[^\s()]|\([^()\n]*\))+?)'
                         r'(?:[ \t]+["\'][^"\'\n]*["\'])?\s*\)')
REFERENCE_LINK = re.compile(r'^ {0,3}\[[^\]\n]+\]:[ \t]*(<[^>\n]+>|\S+)', re.MULTILINE)
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
COMMAND = re.compile(r'(?<![\w./-])(?:brightside|"\$BRIGHTSIDE"|\$BRIGHTSIDE)[ \t]+([a-z][a-z0-9-]*)')


def markdown_prose(path):
    fence = None
    for line in path.read_text(encoding='utf-8').splitlines():
        marker = FENCE.match(line)
        if fence is None and marker:
            fence = marker[1]
        elif fence and marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = None
        elif fence is None:
            yield line


def anchors(path):
    prose = '\n'.join(markdown_prose(path))
    result = set(re.findall(r'''<a\b[^>]*\b(?:id|name)=["']([^"']+)["']''', prose))
    used = set()
    for match in re.finditer(r'^ {0,3}#{1,6}[ \t]+(.+?)$|^(.+?)\n {0,3}(?:=+|-+)[ \t]*$', prose, re.MULTILINE):
        title = (match[1] or match[2]).strip()
        title = re.sub(r'\s+#+$', '', title)
        title = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', title)
        slug = re.sub(r'[^\w\s-]', '', title.lower()).replace(' ', '-')
        anchor, suffix = slug, 1
        while anchor in used:
            anchor = f'{slug}-{suffix}'
            suffix += 1
        used.add(anchor)
    return result | used


def local_links(source):
    prose = '\n'.join(markdown_prose(source))
    for link in INLINE_LINK.findall(prose) + REFERENCE_LINK.findall(prose):
        url = urlsplit(link.removeprefix('<').removesuffix('>'))
        if url.scheme or url.netloc:
            continue
        relative = unquote(url.path)
        target = (source.parent / relative).resolve() if relative else source.resolve()
        yield target, unquote(url.fragment)


def assert_local_links(sources):
    broken = []
    for source in sources:
        for target, anchor in local_links(source):
            if not target.is_relative_to(ROOT) or not target.exists():
                broken.append(f'{source.relative_to(ROOT)}: missing or external path {target}')
            elif anchor and target.suffix.lower() == '.md' and anchor not in anchors(target):
                broken.append(f'{source.relative_to(ROOT)}: missing anchor {target.relative_to(ROOT)}#{anchor}')
    assert not broken, '\n'.join(broken)


def test_agent_entry_points():
    agents = ROOT / 'AGENTS.md'
    assert agents.is_file()
    claude = ROOT / 'CLAUDE.md'
    assert any(target == agents for target, _ in local_links(claude)), 'CLAUDE.md must link to AGENTS.md'
    assert_local_links([claude])
    index = ROOT / 'llms.txt'
    if index.exists():
        assert_local_links([index])


def test_relative_doc_links():
    assert_local_links([ROOT / 'README.md', ROOT / 'AGENTS.md', *sorted((ROOT / 'docs').glob('*.md'))])


def test_documented_subcommands_are_registered(monkeypatch, capsys):
    cmds = set()
    parse_args = argparse.ArgumentParser.parse_args

    def inspect(parser):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                cmds.update(action.choices)
        return parse_args(parser, ['--help'])

    monkeypatch.setattr(argparse.ArgumentParser, 'parse_args', inspect)
    previous_umask = os.umask(0o077)
    try:
        with pytest.raises(SystemExit) as exc:
            cli.main()
    finally:
        os.umask(previous_umask)
    assert exc.value.code == 0 and cmds
    capsys.readouterr()
    invalid = []
    for name in ('README.md', 'AGENTS.md', 'docs/setup.md'):
        path = ROOT / name
        if path.is_file():
            for lineno, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                invalid.extend(f'{name}:{lineno}: {cmd}' for cmd in COMMAND.findall(line) if cmd not in cmds)
    assert not invalid, '\n'.join(invalid)


def test_no_tracked_runtime_artifacts():
    if (ROOT / '.git').exists():
        files = map(Path, filter(None, subprocess.check_output(
            ['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')))
    else:
        files = (path.relative_to(ROOT) for path in ROOT.rglob('*')
                 if path.is_file() and not {'.git', '.venv'}.intersection(path.relative_to(ROOT).parts))
    private_names = {'session.json', 'auth_state.json', 'cookies.json', 'browser-auth.json', 'server-token',
                     'config.json', 'last-computer-sync.json', 'computer-hashes.json'}
    forbidden = []
    for path in files:
        name = path.name.lower()
        if (name in private_names or 'browser-profile' in {part.lower() for part in path.parts}
                or re.search(r'\.sqlite.*$|\.db(?:-(?:wal|shm|journal))?$', name)
                or name.startswith('storage-state') and name.endswith('.json')
                or name.startswith('session-') and name.endswith('.json')
                or name == '.env' or (name.startswith('.env.') and name != '.env.example')):
            forbidden.append(str(path))
    assert not forbidden, '\n'.join(forbidden)


def test_systemd_units_are_portable():
    directory = ROOT / 'deploy/systemd'
    units = sorted(path for path in directory.iterdir() if path.suffix in {'.service', '.timer', '.conf'})
    assert units
    install_target = {'brightside.service': 'default.target', '.timer': 'timers.target'}
    for path in units:
        unit = configparser.ConfigParser(interpolation=None, delimiters=('=',), strict=False)
        with path.open(encoding='utf-8') as stream:
            unit.read_file(stream)
        assert 'Unit' in unit, path.name
        if path.suffix == '.timer':
            assert 'Timer' in unit and (directory / path.with_suffix('.service').name).is_file(), path.name
        else:
            assert 'Service' in unit, path.name
        target = install_target.get(path.name, install_target.get(path.suffix))
        if target:
            assert unit['Install']['WantedBy'] == target, path.name
        if path.suffix == '.service':
            working_dir = unit['Service']['WorkingDirectory']
            assert working_dir == '%h/brightside', path.name
            executable, *args = shlex.split(unit['Service']['ExecStart'])
            assert executable in {f'{working_dir}/.venv/bin/brightside', f'{working_dir}/.venv/bin/python'}, path.name
            if executable.endswith('/python'):
                assert len(args) >= 2 and args[0] == '-m', path.name
                assert (ROOT / 'src' / Path(*args[1].split('.')).with_suffix('.py')).is_file(), path.name
        for section in unit.sections():
            for value in unit[section].values():
                assert not re.search(r'''(?:^|[\s="'/])/(?:home|Users|tmp|private/tmp)/''', value), (path.name, value)


def file_fingerprint(path):
    stat = path.stat()
    return path.read_bytes(), stat.st_ino, stat.st_mtime_ns


@pytest.mark.parametrize('existing_config', [False, True])
def test_setup_rejection_does_not_write_config(tmp_path, monkeypatch, capsys, existing_config):
    home, state = tmp_path / 'home', tmp_path / 'state'
    state.mkdir(mode=0o700)
    client_path = home / '.cursor/mcp.json'
    client_path.parent.mkdir(parents=True)
    client_path.write_text('{"mcpServers":{"other":{"command":"other-server"}}}\n', encoding='utf-8')
    client_before = file_fingerprint(client_path)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('BRIGHTSIDE_STATE_DIR', str(state))
    config = Config(state=state, school=state / 'downloads')
    config_path = state / 'config.json'
    if existing_config:
        config_path.write_text(json.dumps({'school': str(config.school), 'courses': {}}) + '\n', encoding='utf-8')
        config_path.chmod(0o600)
        config_before = file_fingerprint(config_path)

    def assert_unchanged():
        if existing_config:
            assert file_fingerprint(config_path) == config_before
        else:
            assert not config_path.exists() and not config_path.is_symlink()
        assert file_fingerprint(client_path) == client_before

    monkeypatch.setattr(setup, 'install_chromium', lambda: pytest.fail('Unexpected browser installation'))
    monkeypatch.setattr(sys, 'argv', ['brightside', 'setup', '--yes', '--school', 'Example',
                                     '--client', 'cursor', '--skip-login', '--course', '123=example'])
    previous_umask = os.umask(0o077)
    try:
        with pytest.raises(SystemExit) as exc:
            cli.main()
    finally:
        os.umask(previous_umask)
    assert exc.value.code == 2
    assert '--skip-login cannot be combined' in capsys.readouterr().err
    assert_unchanged()

    with pytest.raises(ValueError, match='Invalid --course selection'):
        setup.guided_setup(config, selected_clients=['cursor'], yes=True, course_mappings={'not-an-id': 'example'})
    assert_unchanged()


def test_synthetic_setup_preserves_client_and_selects_only_current_course(tmp_path, monkeypatch, capsys):
    home, state = tmp_path / 'home', tmp_path / 'state'
    client_path = home / '.cursor/mcp.json'
    client_path.parent.mkdir(parents=True)
    unrelated = {'command': 'other-server', 'args': ['serve']}
    client_path.write_text(json.dumps({'mcpServers': {'other': unrelated}}), encoding='utf-8')
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('BRIGHTSIDE_STATE_DIR', str(state))
    for prefix in ('BRIGHTSIDE_', 'COURSELINK_'):
        for setting in ('SERVER_URL', 'SERVER_TOKEN'):
            monkeypatch.delenv(prefix + setting, raising=False)
    monkeypatch.setattr(setup, 'install_chromium', lambda: None)
    school = 'https://lms.example.edu'
    requests = []
    scans = 0
    signed_in = False
    running_states = []
    courses = [
        {'id': '123', 'name': 'Data Systems', 'code': 'DATA 101'},
        {'id': '124', 'name': 'Data Systems Lab', 'code': 'DATA 101L'},
        {'id': '456', 'name': 'Data Systems', 'code': 'DATA 101'},
    ]

    def handler(request):
        nonlocal scans
        requests.append((request.method, request.url.path))
        if request.url.host == 'lms.example.edu':
            assert request.method == 'GET' and request.url.path == '/d2l/api/versions/'
            return httpx.Response(200, json=[{'ProductCode': 'le'}])
        assert request.url.host == '127.0.0.1'
        assert request.headers['Authorization'] == 'Bearer ' + Config.load().token()
        if request.url.path == '/api/status':
            return httpx.Response(200, json={'session': {'state': 'authenticated' if signed_in else 'login_required'},
                'last_scan': {'started_at': scans, 'finished_at': 'complete',
                              'enrolled_course_ids': ['123', '124']}})
        if request.url.path == '/api/scan':
            assert signed_in and json.loads(request.content) == {'force_refresh': True}
            scans += 1
            return httpx.Response(200, json={'queued': True})
        if request.url.path == '/api/courses':
            assert signed_in
            return httpx.Response(200, json={'courses': courses})
        pytest.fail(f'Unexpected synthetic request: {request.method} {request.url}')

    real_client = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(runtime, 'ensure_service', lambda config: running_states.append(config.state))
    argv = ['brightside', 'setup', '--yes', '--school', school, '--client', 'cursor']

    def run(*args):
        monkeypatch.setattr(sys, 'argv', [*argv, *args])
        previous_umask = os.umask(0o077)
        try:
            cli.main()
        finally:
            os.umask(previous_umask)

    run('--skip-login')
    assert Config.load().base_url == school and not Config.load().courses
    assert requests == [('GET', '/d2l/api/versions/'), ('GET', '/api/status')]
    servers = json.loads(client_path.read_text(encoding='utf-8'))['mcpServers']
    assert servers['other'] == unrelated
    assert servers['brightside']['env']['BRIGHTSIDE_STATE_DIR'] == str(state.resolve())
    assert servers['brightside']['command'] == os.path.abspath(sys.executable)
    assert servers['brightside']['args'][-2:] == ['stdio', '--start-service']

    signed_in = True
    requests.clear()
    config_path = state / 'config.json'
    config_before = file_fingerprint(config_path)
    client_before = file_fingerprint(client_path)
    with pytest.raises(SystemExit) as exc:
        run('--course', '456=older-course')
    assert exc.value.code == 1
    assert 'Not currently enrolled in --course IDs: 456' in capsys.readouterr().err
    assert file_fingerprint(config_path) == config_before
    assert file_fingerprint(client_path) == client_before
    assert not Config.load().courses and scans == 1

    run('--course', '123=data-systems')
    assert Config.load().courses == {'123': 'data-systems'}
    assert scans == 3 and ('POST', '/api/login') not in requests
    assert running_states == [state] * 3
    assert json.loads(client_path.read_text(encoding='utf-8'))['mcpServers'] == servers
