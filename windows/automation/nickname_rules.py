"""Local display substitutions learned only from explicit game rejection."""
from .storage import RUNTIME, safe_write_json
import json

PATH = RUNTIME / 'nickname_rules.json'


def rules():
    return json.loads(PATH.read_text(encoding='utf-8')) if PATH.exists() else {'replacements': {}, 'rejections': []}


def safe_name(name):
    replacements = rules()['replacements']
    seen = set()
    while name in replacements and name not in seen:
        seen.add(name)
        name = replacements[name]
    return name.replace('装B', '装乙')


def remember_rejection(name, replacement, evidence):
    data = rules()
    data['rejections'].append({'name': name, 'replacement': replacement, 'evidence': evidence})
    if replacement:
        data['replacements'][name] = replacement
    safe_write_json(PATH, data)


def fallback_name(plan, attempt, reserved):
    stem = plan['target'].rstrip('0123456789')
    suffix = plan['target'][len(stem):]
    candidates = [stem.replace('B', '乙').replace('A', '甲').replace('S', '优').replace('C', '丙') + suffix,
                  '喵' + plan['id'][3:], '猫' + plan['id'][3:]]
    candidates = [name for name in dict.fromkeys(candidates) if name != plan['target'] and name not in reserved]
    return candidates[attempt] if attempt < len(candidates) else None
