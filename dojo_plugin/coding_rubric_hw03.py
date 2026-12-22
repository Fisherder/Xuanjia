import hashlib
import json

RUBRIC_VERSION = 'hw03-ai-thinking-v1'
STAGES = {'basic': '基础部分', 'thinking': '思考题'}
MAIN_RULES = (
    ('normal', '常规格式化与变参接口', ('normal',), 15, 6),
    ('expandable', '可伸展缓冲区与容量边界', ('expandable', 'memory', 'sanitizer'), 15, 6),
    ('crash', '程序崩溃防护与参数校验', ('crash',), 15, 6),
    ('stack_leak', '查看栈内容防护', ('stack_leak',), 10, 4),
    ('mem_write', '内存覆写防护与输入只读', ('mem_write',), 10, 4),
    ('random', '动态随机边界测试', ('random',), 5, 40),
)
REPAIRS = (
    ('expandable_buffer', '思考题 / 可伸展缓冲区', 'repairs/expandable_buffer.c'),
    ('crash_guard', '思考题 / 程序崩溃', 'repairs/crash_guard.c'),
    ('stack_leak', '思考题 / 查看栈内容', 'repairs/stack_leak.c'),
    ('memory_overwrite', '思考题 / 内存覆写', 'repairs/memory_overwrite.c'),
)
AI_RULES = tuple(
    {
        'id': 'repair.' + key,
        'title': title,
        'file': rel_path,
        'maxScore': 5,
    }
    for key, title, rel_path in REPAIRS
)


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()


def criterion(identifier, title, stage, maximum, rows, expected, gate=True):
    passed = sum(r.get('passed') is True for r in rows)
    score = round(maximum * min(passed, expected) / expected, 2) if gate and expected else 0
    complete = gate and len(rows) >= expected and all(r.get('passed') is True for r in rows)
    return {
        'id': identifier,
        'title': title,
        'stage': stage,
        'score': score,
        'maxScore': maximum,
        'status': 'complete' if complete else 'partial' if score else 'missing',
        'passedChecks': passed,
        'expectedChecks': expected,
        'evidence': [r.get('id') for r in rows if r.get('id')],
        'missingChecks': [r.get('name') for r in rows if r.get('passed') is not True],
    }


def grade_results(results, formal=True):
    groups = {}
    for index, raw in enumerate(results):
        row = dict(raw)
        row.setdefault('id', f'check-{index + 1}')
        groups.setdefault(row.get('component', 'unknown'), []).append(row)

    main = groups.get('main', [])
    main_gate = (
        len([r for r in main if r.get('group') in ('compile', 'interface') and r.get('passed') is True]) == 2
        and len([r for r in main if r.get('group') in ('compile', 'interface')]) == 2
    )

    criteria = []
    for key, title, categories, maximum, expected in MAIN_RULES:
        if key == 'random' and not formal:
            criteria.append({
                'id': 'main.random',
                'title': title,
                'stage': 'basic',
                'score': 0,
                'maxScore': maximum,
                'status': 'not-run',
                'evidence': [],
                'missingChecks': ['正式核验（make submit）才运行 40 组动态随机边界测试'],
            })
            continue
        selected = [r for r in main if r.get('group') in categories]
        criteria.append(criterion('main.' + key, title, 'basic', maximum, selected, expected, main_gate))

    st_rows = groups.get('student-tests', [])
    st_gate_rows = [r for r in st_rows if r.get('group') in ('compile', 'self', 'reference')]
    st_gate = (
        all(sum(r.get('group') == g for r in st_gate_rows) == 1 for g in ('compile', 'self', 'reference'))
        and all(r.get('passed') is True for r in st_gate_rows)
    )
    st_mutants = [r for r in st_rows if r.get('group') == 'mutant']
    st_item = criterion('student.tests', '自编测试与四类漏洞检出', 'basic', 10, st_mutants, 4, st_gate)
    if not st_gate:
        st_item['missingChecks'] = [r.get('name') for r in st_rows if r.get('passed') is not True] or ['自编测试未编译或未同时通过自身与参考实现']
    criteria.append(st_item)

    for key, title, rel_path in REPAIRS:
        rows = groups.get('repair.' + key, [])
        exact_groups = (('source', 1), ('compile', 1), ('interface', 1), ('sanitizer', 1), ('repair-regression', 4))
        machine_ok = all(sum(r.get('group') == g for r in rows) == c for g, c in exact_groups) and all(
            r.get('passed') is True for r in rows
        )
        passed = sum(r.get('passed') is True for r in rows)
        criteria.append({
            'id': 'repair.' + key,
            'title': title,
            'stage': 'thinking',
            'file': rel_path,
            'score': 0,
            'maxScore': 5,
            'status': 'pending' if formal else 'not-run',
            'machinePassed': bool(machine_ok),
            'passedChecks': passed,
            'expectedChecks': 8,
            'evidence': [r.get('id') for r in rows if r.get('id')],
            'missingChecks': [r.get('name') for r in rows if r.get('passed') is not True],
        })

    basic_entries = [c for c in criteria if c['stage'] == 'basic']
    basic_passed = (
        formal
        and all(c['status'] == 'complete' for c in basic_entries)
        and bool(main)
        and all(r.get('passed') is True for r in main)
        and bool(st_rows)
        and all(r.get('passed') is True for r in st_rows)
    )
    basic_score = round(sum(c['score'] for c in basic_entries), 2)

    stages = {
        'basic': {
            'title': STAGES['basic'],
            'score': basic_score,
            'maxScore': 80,
            'passed': basic_passed,
        },
        'thinking': {
            'title': STAGES['thinking'],
            'score': 0,
            'maxScore': 20,
            'passed': False,
        },
    }
    return {
        'rubricVersion': RUBRIC_VERSION,
        'criteria': criteria,
        'stages': stages,
        'objectiveScore': basic_score,
        'maxObjectiveScore': 80,
        'maxAiScore': 20,
        'formal': formal,
    }


def normalize_ai_review(value, payload):
    if not isinstance(value, dict) or value.get('submissionSha256') != payload.get('submissionSha256'):
        raise ValueError('AI 评判未绑定本次源码')
    if not isinstance(value.get('criteria'), list):
        raise ValueError('AI 评判缺少量规结果')
    by_id = {r.get('id'): r for r in value['criteria'] if isinstance(r, dict)}
    grading_by_id = {c.get('id'): c for c in (payload.get('grading') or {}).get('criteria', []) if isinstance(c, dict)}
    output = []
    completed = [c['title'] for c in (payload.get('grading') or {}).get('criteria', []) if c.get('stage') == 'basic' and c.get('status') == 'complete']
    missing = [c['title'] for c in (payload.get('grading') or {}).get('criteria', []) if c.get('stage') == 'basic' and c.get('status') != 'complete']

    for rule in AI_RULES:
        raw = by_id.get(rule['id'])
        if not raw or not isinstance(raw.get('passed'), bool):
            raise ValueError(f'AI 评判缺少布尔判定字段 passed: {rule["id"]}')
        raw_score = raw.get('score')
        if type(raw_score) not in (int, float) or raw_score not in (0, rule['maxScore'], 0.0, float(rule['maxScore'])):
            raise ValueError(f'AI 评判分值必须为 0 或 {rule["maxScore"]}: {rule["id"]}')
        if bool(raw['passed']) != (raw_score == rule['maxScore']):
            raise ValueError(f'AI 评判 passed 与 score 不一致: {rule["id"]}')

        machine_passed = bool((grading_by_id.get(rule['id']) or {}).get('machinePassed'))
        file_entry = (payload.get('sources') or {}).get(rule['file'])
        file_lines = str((file_entry or {}).get('text', '')).splitlines()
        citations = raw.get('citations')
        verified = []
        if file_lines:
            if not isinstance(citations, list) or not citations:
                raise ValueError(f'AI 评判必须引用源码证据: {rule["id"]}')
            for cite in citations[:5]:
                file = (payload.get('sources') or {}).get(cite.get('file')) if isinstance(cite, dict) else None
                line = cite.get('line') if isinstance(cite, dict) else None
                quote = cite.get('quote') if isinstance(cite, dict) else None
                lines = str((file or {}).get('text', '')).splitlines()
                if (
                    not file
                    or type(line) is not int
                    or not 1 <= line <= len(lines)
                    or not isinstance(quote, str)
                    or not quote.strip()
                    or quote not in lines[line - 1]
                ):
                    raise ValueError(f'AI 引用不能在所保存的源码中定位: {rule["id"]}')
                verified.append({'file': cite['file'], 'line': line, 'quote': quote[:240]})
        reason = str(raw.get('reason') or '')[:600]
        if machine_passed and raw['passed']:
            passed = True
            score = rule['maxScore']
            completed.append(rule['title'])
        else:
            passed = False
            score = 0
            if raw['passed'] and not machine_passed:
                reason = ('沙箱编译/源码变更/安全回归未全部通过，思考题按 0 分计。' + reason)[:600]
            missing.append(rule['title'])

        output.append({
            'id': rule['id'],
            'title': rule['title'],
            'file': rule['file'],
            'passed': passed,
            'score': score,
            'maxScore': rule['maxScore'],
            'status': 'observed' if passed else 'needs-improvement',
            'reason': reason,
            'citations': verified,
        })

    return {
        'criteria': output,
        'score': round(sum(r['score'] for r in output), 2),
        'maxScore': 20,
        'feedback': str(value.get('feedback') or '')[:1600],
        'submissionSha256': payload['submissionSha256'],
        'status': 'suggested',
        'completed': completed,
        'missing': missing,
    }
