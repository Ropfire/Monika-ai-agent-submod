"""Prompt examples must be accepted by the shipped expression catalog."""
import json
from pathlib import Path

from backend.agent.expression_parser import ExpressionParser


def test_native_2eub_preserved_in_both_parser_outputs():
    parser = ExpressionParser()
    raw = '[e:2eub] Это интересно!'
    assert parser.parse(raw)[1] == '2eub'
    assert parser.parse_segments(raw)[0] == [{'expression': '2eub', 'text': 'Это интересно!'}]


def test_all_is_complete_unique_and_localized():
    path = Path(__file__).resolve().parents[2] / 'backend' / 'agent' / 'emotions.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    categories = data.get('categories', {})
    all_items = data.get('all', [])
    category_codes = {item['code'] for items in categories.values() for item in items if isinstance(items, list)}
    all_codes = [item['code'] for item in all_items]
    assert len(all_codes) == len(set(all_codes))
    assert set(all_codes) == category_codes
    assert all(item.get('zh') for item in all_items)
