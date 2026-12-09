from pathlib import Path
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / 'app.py'


def start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # local history goes to a throwaway folder
    (tmp_path / 'examples').mkdir()
    (tmp_path / 'examples' / 'context.diff').write_text((APP.parent / 'examples' / 'context.diff').read_text())
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    assert not app.exception
    return app


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception
    return app.session_state['table']


def test_demo_table_mutual_review_and_enough(tmp_path, monkeypatch):
    app = start(tmp_path, monkeypatch)
    table = click(app, 'sit_down')
    assert table['calls'] == 0 and table['messages'] == []
    assert click(app, 'propose_both')['calls'] == 2
    table = click(app, 'cross_review')
    assert table['calls'] == 4 and {f['reviewer'] for f in table['findings']} == {'GPT', 'Claude'}
    assert any('SCRIPTED DEMO' in w.value for w in app.warning)
    click(app, 'acc_F1')
    table = click(app, 'enough')
    assert table['status'] == 'accepted' and table['decision']['signed_off_by']
    assert table['calls'] == 5
    app.button(key='next_task').click().run()
    assert not app.exception and 'table' not in app.session_state
    assert 'Accepted at the previous table' in app.session_state['context']


def test_chat_mention_gives_the_floor_and_questions_pause(tmp_path, monkeypatch):
    app = start(tmp_path, monkeypatch)
    click(app, 'sit_down')
    app.chat_input[0].set_value('@Claude what would you change?').run()
    table = app.session_state['table']
    assert [m['speaker'] for m in table['messages']] == ['chair', 'Claude', 'Claude']
    assert table['pending_questions'] and app.button(key='propose_GPT').disabled
    app.chat_input[0].set_value('Raise ValueError').run()
    table = app.session_state['table']
    assert table['messages'][-1]['kind'] == 'answer' and not app.button(key='propose_GPT').disabled


def test_live_requires_explicit_consent_before_start(tmp_path, monkeypatch):
    app = start(tmp_path, monkeypatch)
    app.radio[0].set_value('live').run()
    assert app.button(key='sit_down').disabled
    assert not app.exception
