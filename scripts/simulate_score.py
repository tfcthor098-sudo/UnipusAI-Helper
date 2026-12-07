"""Simulate weighted single-choice scores using a local test fixture only."""

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import math
from pathlib import Path


FIXTURE_TYPE = 'offline_score_fixture_v1'
MAX_POINT_UNITS = 100_000
MAX_QUESTIONS = 1000
MAX_FIXTURE_BYTES = 512 * 1024


@dataclass(frozen=True)
class Choice:
    question_id: str
    point_units: int
    correct: str
    distractor: str


def _fields(value, expected, label):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError(f'{label} 必须且只能包含这些字段：{", ".join(sorted(expected))}')


def _scaled_units(value, decimals, upper_units, label):
    if type(value) not in (int, Decimal):
        raise ValueError(f'{label} 必须是数字')
    decimal = Decimal(value)
    if (not decimal.is_finite() or decimal < 0 or decimal.as_tuple().exponent < -decimals
            or decimal > Decimal(upper_units).scaleb(-decimals)):
        raise ValueError(f'{label} 超出范围或小数位超过 {decimals} 位')
    return int(decimal.scaleb(decimals)) if decimal else 0


def _nonempty_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label} 必须是非空字符串')
    return value.strip()


def _parse_fixture(fixture):
    _fields(fixture, ('fixture_type', 'fixed_score', 'questions'), '夹具')
    if fixture['fixture_type'] != FIXTURE_TYPE:
        raise ValueError(f'只接受 {FIXTURE_TYPE} 离线测试夹具')
    fixed = fixture['fixed_score']
    _fields(fixed, ('earned_points', 'max_points'), 'fixed_score')
    fixed_max = _scaled_units(fixed['max_points'], 2, MAX_POINT_UNITS, '固定部分满分')
    fixed_earned = _scaled_units(fixed['earned_points'], 2, fixed_max, '固定部分得分')
    raw_questions = fixture['questions']
    if not isinstance(raw_questions, list) or len(raw_questions) > MAX_QUESTIONS:
        raise ValueError(f'questions 必须是至多 {MAX_QUESTIONS} 道题的数组')

    ids = set()
    choices = []
    for index, raw in enumerate(raw_questions, 1):
        label = f'第 {index} 道题'
        _fields(raw, ('id', 'type', 'points', 'verified', 'correct', 'options'), label)
        question_id = _nonempty_text(raw['id'], f'{label} ID')
        if question_id in ids:
            raise ValueError(f'{label} ID 重复')
        ids.add(question_id)
        if raw['type'] != 'single_choice' or raw['verified'] is not True:
            raise ValueError(f'{label} 必须是人工核验过正确选项的单选题')
        point_units = _scaled_units(raw['points'], 2, MAX_POINT_UNITS, f'{label} 分值')
        if not point_units:
            raise ValueError(f'{label} 分值必须大于 0')
        if not isinstance(raw['options'], list) or len(raw['options']) < 2:
            raise ValueError(f'{label} 至少需要两个实际选项')
        options = [_nonempty_text(option, f'{label} 选项') for option in raw['options']]
        normalized = {option.casefold(): option for option in options}
        if len(normalized) != len(options):
            raise ValueError(f'{label} 选项不可重复')
        correct = normalized.get(_nonempty_text(raw['correct'], f'{label} 正确选项').casefold())
        if correct is None:
            raise ValueError(f'{label} 的正确选项不在实际选项中')
        distractor = next(option for option in options if option != correct)
        choices.append(Choice(question_id, point_units, correct, distractor))

    total = fixed_max + sum(choice.point_units for choice in choices)
    if not 0 < total <= MAX_POINT_UNITS:
        raise ValueError(f'满分必须大于 0 且不超过 {MAX_POINT_UNITS // 100} 分')
    return choices, fixed_earned, total


def _percentage(points, total):
    return round(100 * points / total, 10)


def simulate_score(fixture, target):
    """Return the nearest achievable fixture score and its simulated choice changes."""
    choices, fixed_earned, total = _parse_fixture(fixture)
    try:
        target_units = _scaled_units(Decimal(str(target)), 4, 1_000_000, '目标百分比')
    except InvalidOperation as exc:
        raise ValueError('目标百分比必须是数字') from exc
    target_earned = Fraction(total * target_units, 1_000_000)
    baseline = fixed_earned + sum(choice.point_units for choice in choices)
    ideal_deduction = baseline - target_earned

    reachable = [1]
    for choice in choices:
        previous = reachable[-1]
        reachable.append(previous | (previous << choice.point_units))
    all_deductions = reachable[-1]

    floor = min(math.floor(ideal_deduction), all_deductions.bit_length() - 1)
    at_most = all_deductions & ((1 << (floor + 1)) - 1) if floor >= 0 else 0
    higher_score = at_most.bit_length() - 1 if at_most else None
    ceil = max(0, math.ceil(ideal_deduction))
    at_least = all_deductions >> ceil
    lower_score = ceil + (at_least & -at_least).bit_length() - 1 if at_least else None
    nearest = min((score for score in (higher_score, lower_score) if score is not None),
                  key=lambda deduction: (abs(deduction - ideal_deduction), deduction))

    remaining = nearest
    changes = []
    for index in range(len(choices) - 1, -1, -1):
        if not remaining:
            break
        if not ((reachable[index] >> remaining) & 1):
            choice = choices[index]
            changes.append({'id': choice.question_id, 'correct': choice.correct,
                            'simulated_choice': choice.distractor, 'deducted_points': choice.point_units / 100})
            remaining -= choice.point_units

    return {
        'target_percent': target_units / 10_000,
        'exact_target_reachable': nearest == ideal_deduction,
        'achieved_percent': _percentage(baseline - nearest, total),
        'achieved_points': (baseline - nearest) / 100,
        'total_points': total / 100,
        'achievable_percent_range': [_percentage(fixed_earned, total), _percentage(baseline, total)],
        'nearest_at_or_above_percent': None if higher_score is None else _percentage(baseline - higher_score, total),
        'nearest_at_or_below_percent': None if lower_score is None else _percentage(baseline - lower_score, total),
        'simulated_changes': list(reversed(changes)),
    }


def _unique_json_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('夹具含有重复的 JSON 字段')
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(description='仅离线模拟人工核验的单选题得分，不读取项目配置或提交答案。')
    parser.add_argument('fixture', type=Path, help='本机 JSON 测试夹具路径')
    parser.add_argument('--target', required=True, help='0 至 100 的目标百分比，最多四位小数')
    args = parser.parse_args(argv)
    try:
        if args.fixture.suffix.lower() != '.json' or str(args.fixture).startswith(('\\\\', '//')):
            raise ValueError('必须提供本机 JSON 夹具路径')
        with args.fixture.open('rb') as fixture_file:
            payload = fixture_file.read(MAX_FIXTURE_BYTES + 1)
        if len(payload) > MAX_FIXTURE_BYTES:
            raise ValueError('JSON 夹具不能超过 512 KiB')
        fixture = json.loads(payload.decode('utf-8-sig'), parse_float=Decimal,
                             object_pairs_hook=_unique_json_object)
        result = simulate_score(fixture, args.target)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
