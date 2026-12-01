"""Test double of the `claude` and `codex` plugin CLIs, as far as install/machinery.py uses them: marketplaces and
plugins kept per tool in a JSON file ($FAKE_CLI_STATE), every call logged to its `log`. `fakecli.py claude|codex <args…>`;
a call whose argument line contains $FAKE_CLI_FAIL exits 1 with a message. The version a plugin gets is the one in
the marketplace folder's manifest at install or update time, as the real CLIs read it. Not a test itself."""
import json
import os
import sys


def load(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {'log': []}


def manifest(folder):
    with open(os.path.join(folder, '.claude-plugin', 'marketplace.json'), encoding='utf-8') as f:
        market = json.load(f)
    plugin = market['plugins'][0]
    with open(os.path.join(folder, '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
        return market['name'], plugin['name'], json.load(f)['version']


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def main(argv):
    tool, args = argv[0], argv[1:]
    path = os.environ['FAKE_CLI_STATE']
    whole = load(path)
    line = ' '.join(args)
    whole['log'].append(f'{tool} {line}')
    state = whole.setdefault(tool, {'marketplaces': {}, 'plugins': {}})
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(whole, f)
    if os.environ.get('FAKE_CLI_FAIL') and os.environ['FAKE_CLI_FAIL'] in line:
        fail(f'fake {tool}: refused `{line}`')
    args = [a for a in args if a != '--json']
    if args[:1] != ['plugin']:
        fail(f'fake {tool}: unknown command {line}')
    verb = args[1]
    rest = args[2:]
    out = None
    if verb == 'marketplace':
        sub = rest[0]
        if sub == 'list':
            if tool == 'claude':
                out = [{'name': n, 'source': 'directory', 'path': p, 'installLocation': p}
                       for n, p in state['marketplaces'].items()]
            else:
                out = {'marketplaces': [{'name': n, 'root': p,
                                         'marketplaceSource': {'sourceType': 'local', 'source': p}}
                                        for n, p in state['marketplaces'].items()]}
        elif sub == 'add':
            name, _, _ = manifest(rest[1])
            if name in state['marketplaces'] and state['marketplaces'][name] != rest[1]:
                fail(f'fake {tool}: marketplace {name} is already registered from another source')
            state['marketplaces'][name] = rest[1]
            out = {'marketplaceName': name}
        elif sub == 'remove':
            name = rest[1]
            state['marketplaces'].pop(name, None)
            state['plugins'] = {r: p for r, p in state['plugins'].items() if not r.endswith('@' + name)}
            out = {}
        elif sub in ('update', 'upgrade'):
            out = {}
        else:
            fail(f'fake {tool}: unknown marketplace command {sub}')
    elif verb == 'list':
        if tool == 'claude':
            out = [dict(id=r, scope='user', **p) for r, p in state['plugins'].items()]
        else:
            out = {'installed': [dict(pluginId=r, installed=True, **p) for r, p in state['plugins'].items()]}
    elif verb in ('install', 'update', 'add'):
        ref = rest[0]
        market = ref.split('@', 1)[1]
        folder = state['marketplaces'].get(market)
        if folder is None:
            fail(f'fake {tool}: marketplace {market} is not registered')
        _, _, version = manifest(folder)
        state['plugins'][ref] = {'version': version, 'enabled': True}
        out = {'pluginId': ref, 'version': version}
    else:
        fail(f'fake {tool}: unknown command {line}')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(whole, f)
    print(json.dumps(out))


if __name__ == '__main__':
    main(sys.argv[1:])
