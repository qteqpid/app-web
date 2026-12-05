"""Prepare a candidate Nginx file without mutating the installed configuration."""
import re
import sys
from pathlib import Path

INCLUDE = 'include /etc/nginx/snippets/smth-topic-mappings.conf;'


def blocks(text):
    # Ignore quoted braces and comments, keeping offsets stable for insertion.
    masked = re.sub(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\#[^\n]*''',
                    lambda m: ' ' * len(m.group()), text)
    for start in re.finditer(r'\bserver\s*\{', masked):
        opening = masked.index('{', start.start())
        depth = 1
        for offset in range(opening + 1, len(masked)):
            if masked[offset] == '{':
                depth += 1
            elif masked[offset] == '}':
                depth -= 1
                if depth == 0:
                    yield opening, offset, masked[opening + 1:offset]
                    break
        else:
            raise ValueError('unbalanced Nginx server block')


def candidate(text):
    targets = []
    for opening, closing, body in blocks(text):
        names = re.findall(r'\bserver_name\s+([^;]+);', body)
        https = re.search(r'\blisten\s+(?:[^;\s]*:)?443\b[^;]*;', body)
        if https and any('smth.qteqpid.cn' in names.split() for names in names):
            targets.append((opening, closing))
    if not targets:
        return None
    if len(targets) != 1:
        raise ValueError('multiple HTTPS servers for smth.qteqpid.cn; inspect manually')
    opening, closing = targets[0]
    if INCLUDE in text[opening:closing]:
        return text
    return text[:closing] + '    ' + INCLUDE + '\n' + text[closing:]


def prepare(dump):
    matches = []
    # nginx -T identifies each original source file in this format.
    paths = re.findall(r'^# configuration file ([^\n]+):$', dump, re.M)
    for path in dict.fromkeys(paths):
        source = Path(path).resolve(strict=True)
        text = source.read_text()
        result = candidate(text)
        if result is not None:
            matches.append((source, result))
    if len(matches) != 1:
        raise ValueError('expected exactly one installed HTTPS server for smth.qteqpid.cn')
    return matches[0]


if __name__ == '__main__':
    source, result = prepare(Path(sys.argv[1]).read_text())
    Path(sys.argv[2]).write_text(result)
    print(source)
