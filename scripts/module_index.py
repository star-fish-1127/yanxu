#!/usr/bin/env python3
"""Generate the module locator from one module list and the existing test map."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'scripts/modules.json'
TEST_MAP = ROOT / 'scripts/test-map.json'
OUTPUT = ROOT / 'docs/module-index.md'


def build():
    modules = json.loads(SOURCE.read_text(encoding='utf-8'))['modules']
    test_map = json.loads(TEST_MAP.read_text(encoding='utf-8'))
    rows = []
    for module in modules:
        files = module['frontend'] + module['api'] + module['services']
        targets = sorted({target for name in files for target in test_map.get(name, [])})
        tests = sorted({target for target in targets if target.endswith('.py') or target == 'unit'})
        browsers = sorted({target.removeprefix('browser:') for target in targets
                           if target.startswith('browser:') or target == 'e2e'})
        rows.append(dict(module, tests=tests, browsers=browsers))
    return rows


def render(rows):
    lines = ['# 研序模块索引', '',
             '<!-- 由 scripts/module_index.py 生成；只修改 scripts/modules.json 与 scripts/test-map.json。 -->', '',
             '用于按业务定位代码和受影响测试。未直接映射的文件修改按执行器规则扩大范围，不能据此省略测试。', '']
    for row in rows:
        lines.append(f"## {row['name']}")
        for key, label in (('frontend', '页面'), ('api', 'API'), ('services', 'Service/脚本')):
            values = row[key]
            lines.append(f"- {label}：" + ('、'.join(f'`{value}`' for value in values) if values else '无'))
        lines.append('- 数据模型：' + '、'.join(f'`{value}`' for value in row['models']))
        lines.append('- 测试：' + ('、'.join(f'`{value}`' for value in row['tests']) if row['tests'] else '影响不明，扩大范围'))
        lines.append('- 浏览器：' + ('、'.join(f'`{value}`' for value in row['browsers']) if row['browsers'] else '无直接映射'))
        lines.append('')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Only verify that the generated index is current')
    parser.add_argument('--json', action='store_true', help='Print the locator as JSON without writing files')
    args = parser.parse_args()
    rows = build()
    if args.json:
        print(json.dumps({'modules': rows}, ensure_ascii=False))
        return 0
    content = render(rows)
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text(encoding='utf-8') != content:
            print('module-index.md is stale; run scripts/module_index.py')
            return 1
        print('module-index.md is current')
        return 0
    OUTPUT.write_text(content, encoding='utf-8')
    print(f'generated {OUTPUT.relative_to(ROOT)} modules={len(rows)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
