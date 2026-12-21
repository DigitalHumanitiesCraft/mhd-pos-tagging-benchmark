"""Tests for `mhd-bench tag` and `mhd-bench decide` with a fake model service.

The adapters are the real ones, only the web call is replaced (tests/fake_openai.py).
The texts are invented and only look like Middle High German.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli_tagging
from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.tables import read_records, read_rows, write_rows
from tests.fake_openai import Provider

TEXT = (
    "Dô ſprach der rîter, „vil ſchône ſwert.“\n"
    "12 unde heili⸗\n"
    "go man (daz ſprach er) ſtarc.\n"
    "=ab +x @y ſprach vil.\n"
)
MODELS = "groq:ma,mistral:mb"


@pytest.fixture
def provider(monkeypatch):
    fake = Provider()
    fake.rules = {
        "ma": {"ſprach": "VRB", "der": "DET"},
        "mb": {"vil": "ADV", "ſwert": "ADJ"},
    }
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def text_file(tmp_path):
    path = tmp_path / "text.txt"
    path.write_text(TEXT, encoding="utf-8")
    return path


def run(args, *, input=None):
    return CliRunner().invoke(cli, [str(a) for a in args], input=input)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tag_two(text_file, out, *extra):
    return run(["tag", text_file, "--models", MODELS, "--out", out, "--yes", *extra])


def fill_decisions(decide_path: Path, key_path: Path, truth, *, leave_open=0, none_right=0):
    """Do what a person does in Excel: write 1, 2 or 0 in your_choice."""
    rows = read_rows(decide_path)
    key = json.loads(key_path.read_text(encoding="utf-8"))
    first = {str(d["no"]): d["first"] for d in key["disputes"]}
    rows_by_no = {str(r["no"]): r for r in key["rows"]}
    for n, row in enumerate(rows[1:]):
        no = row[0]
        if n < leave_open:
            continue
        if n < leave_open + none_right:
            row[7] = "0"
            continue
        right_model = truth(rows_by_no[no]["word"])
        row[7] = "1" if first[no] == right_model else "2"
    write_rows(decide_path, rows)


class TestRoundTrip:
    def test_text_to_final_table(self, provider, text_file, tmp_path):
        out = tmp_path / "tagged"
        result = tag_two(text_file, out)
        print(result.output)
        assert result.exit_code == 0, result.output

        # the tables, and the word column is the input without white space
        rows = read_rows(out / "text-tagged.xlsx")
        assert rows[0] == ["no", "line", "word", "sent_as", "tag", "check"]
        assert "".join(r[2] for r in rows[1:]) == "".join(TEXT.split())
        assert read_rows(out / "text-tagged.tsv") == rows
        by_word = {r[2]: r for r in rows[1:]}
        assert by_word["heili⸗go"][3] == "heiligo" and by_word["heili⸗go"][1] == "2"
        assert by_word["Dô"][3] == ""
        assert by_word["."][4] == "" and by_word["12"][4] == ""
        assert by_word["ſprach"][4] == "VRB"
        assert [r[2] for r in rows[1:] if r[5] == "CHECK"] == [
            "ſprach", "der", "vil", "ſwert", "ſprach", "ſprach", "vil",
        ]

        # the decision table: only disputes, answers shuffled, key beside it
        records = read_records(out / "text-decide.xlsx")
        assert len(records) == 7
        assert set(records[0]) == {
            "no", "line", "before", "word", "after", "answer_1", "answer_2", "your_choice",
        }
        assert records[0]["before"] == "Dô" and records[0]["word"] == "ſprach"
        assert records[0]["after"].startswith("der rîter,")
        key = json.loads((out / "text-decide-key.json").read_text(encoding="utf-8"))
        assert key["models"] == {"A": "groq:ma", "B": "mistral:mb"}
        assert {d["first"] for d in key["disputes"]} == {"A", "B"}

        # a person decides: ſprach and der are right in model A, the rest in model B
        # (one stays open and one is none of them, so the verdict has to wait)
        fill_decisions(
            out / "text-decide.xlsx", out / "text-decide-key.json",
            truth=lambda word: "A" if word in ("ſprach", "der") else "B",
            leave_open=1, none_right=1,
        )
        before = sha(out / "text-decide.xlsx")
        done = run(["decide", out / "text-decide.xlsx"])
        print(done.output)
        assert done.exit_code == 0, done.output
        assert sha(out / "text-decide.xlsx") == before
        assert "1 open" in done.output and "neither on 1" in done.output
        assert "too close" not in done.output  # no verdict while a row is open
        final = read_rows(out / "text-final.xlsx")
        assert final[0] == ["no", "line", "word", "sent_as", "tag", "source"]
        sources = [r[5] for r in final[1:]]
        assert sources.count("open") == 1 and sources.count("neither is right") == 1
        assert sources.count("your choice") == 5
        assert sources.count("both models") == len(
            [r for r in rows[1:] if r[4] and r[5] == ""]
        )
        assert "".join(r[2] for r in final[1:]) == "".join(TEXT.split())

    def test_output_names_the_company_and_the_check_warning(self, provider, text_file, tmp_path):
        result = tag_two(text_file, tmp_path / "o")
        assert "Your text will be sent to:" in result.output
        assert "Anthropic" not in result.output
        assert "Groq (groq:ma)" in result.output and "Mistral AI (mistral:mb)" in result.output
        assert "An empty check does not mean right." in result.output
        assert "caught only about one in five of all errors" in result.output
        assert "MHDBDB tags only" not in result.output  # default tags: measured

    def test_own_tags_say_the_warning_was_not_measured_for_them(
        self, provider, text_file, tmp_path
    ):
        tags = tmp_path / "mine.tsv"
        tags.write_text("NOUN\ta thing\nVERB\tan action\n", encoding="utf-8")
        provider.default = "NOUN"
        provider.rules = {}
        result = tag_two(text_file, tmp_path / "o", "--tags", tags)
        assert result.exit_code == 0, result.output
        assert "MHDBDB tags only" in result.output
        assert "Tags: mine (2 tags)" in result.output

    def test_no_message_has_a_dash_or_a_semicolon_sentence(self, provider, text_file, tmp_path):
        output = tag_two(text_file, tmp_path / "o").output + run(
            ["decide", tmp_path / "o" / "text-decide.xlsx"]).output
        for bad in ("\u2014", "\u2013", " -- ", ";"):
            assert bad not in output


class TestHowTheCommandAsks:
    def test_without_terminal_and_without_yes_nothing_is_sent(
        self, provider, text_file, tmp_path
    ):
        result = run(["tag", text_file, "--models", MODELS, "--out", tmp_path / "o"])
        assert result.exit_code == 1
        assert "no terminal" in result.output and "--yes" in result.output
        assert provider.calls == []
        assert "Your text will be sent to:" in result.output

    def test_no_stops_before_the_first_call(self, provider, text_file, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_tagging, "_stdin_is_terminal", lambda: True)
        result = run(["tag", text_file, "--models", MODELS, "--out", tmp_path / "o"],
                     input="n\n")
        assert result.exit_code == 1
        assert "Nothing was sent." in result.output
        assert provider.calls == []

    def test_yes_at_the_prompt_goes_on(self, provider, text_file, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_tagging, "_stdin_is_terminal", lambda: True)
        result = run(["tag", text_file, "--models", MODELS, "--out", tmp_path / "o"],
                     input="y\n")
        assert result.exit_code == 0, result.output
        assert provider.calls

    def test_a_cloud_model_of_ollama_is_announced_and_needs_a_yes(self, provider, text_file, tmp_path):
        result = run(["tag", text_file, "--models", "ollama:ma:120b-cloud", "--out", tmp_path / "o"])
        assert result.exit_code == 1
        assert "  Ollama (ollama:ma:120b-cloud)" in result.output
        assert "stays on this computer" not in result.output
        assert "--yes" in result.output
        assert provider.calls == []

    def test_a_local_model_next_to_a_company_is_not_listed_as_one(self, provider, text_file, tmp_path):
        result = run(["tag", text_file, "--models", "mistral:ma,ollama:mb", "--out", tmp_path / "o"])
        assert "  Mistral AI (mistral:ma)\nWhoever is named here" in result.output
        assert "On this computer, without sending it: ollama:mb" in result.output

    def test_a_local_model_needs_no_question(self, provider, text_file, tmp_path):
        result = run(["tag", text_file, "--models", "ollama:ma", "--out", tmp_path / "o"])
        assert result.exit_code == 0, result.output
        assert "Your text stays on this computer (ollama:ma)." in result.output
        assert "sent to" not in result.output
        assert "Send your text" not in result.output
        # one model: no decision table, and the output says why
        assert not (tmp_path / "o" / "text-decide.xlsx").exists()
        assert "no check column" in result.output
        assert read_rows(tmp_path / "o" / "text-tagged.xlsx")[0] == [
            "no", "line", "word", "sent_as", "tag",
        ]

    def test_the_same_model_name_on_two_routes_is_asked_twice(
        self, provider, text_file, tmp_path
    ):
        provider.rules = {}
        out = tmp_path / "o"
        assert run(["tag", text_file, "--models", "groq:m", "--out", out, "--yes"]).exit_code == 0
        for p in out.glob("text-*"):
            p.unlink()
        result = run(["tag", text_file, "--models", "mistral:m", "--out", out, "--yes"])
        assert result.exit_code == 0, result.output
        assert len(provider.calls) == 2  # mistral did not replay the saved answers of groq

    def test_three_models_are_refused(self, provider, text_file, tmp_path):
        result = run(["tag", text_file, "--models", "groq:a,mistral:b,ollama:c",
                      "--out", tmp_path / "o", "--yes"])
        assert result.exit_code != 0
        assert "one or two models" in result.output
        assert provider.calls == []

    def test_unknown_route_is_refused(self, provider, text_file, tmp_path):
        result = run(["tag", text_file, "--models", "gpt:x", "--out", tmp_path / "o", "--yes"])
        assert result.exit_code != 0
        assert "Unknown route 'gpt'" in result.output

    def test_missing_key_is_explained(self, provider, text_file, tmp_path, monkeypatch):
        monkeypatch.delenv("MISTRAL_API_KEY")
        result = run(["tag", text_file, "--models", "mistral:x", "--out", tmp_path / "o",
                      "--yes"])
        assert result.exit_code == 1
        assert "mistral:x cannot be used" in result.output and "MISTRAL_API_KEY" in result.output
        assert "--api-key" not in result.output, "tag has no such option"
        assert provider.calls == []


class TestFilesAreNeverReplaced:
    def test_existing_decision_table_stops_the_run(self, provider, text_file, tmp_path):
        out = tmp_path / "o"
        assert tag_two(text_file, out).exit_code == 0
        decide = out / "text-decide.xlsx"
        fill_decisions(decide, out / "text-decide-key.json", truth=lambda w: "A")
        digest = sha(decide)
        calls = len(provider.calls)

        again = tag_two(text_file, out)
        assert again.exit_code == 1
        assert "exist already" in again.output and "text-decide.xlsx" in again.output
        assert sha(decide) == digest
        assert len(provider.calls) == calls

    def test_existing_final_table_needs_replace(self, provider, text_file, tmp_path):
        out = tmp_path / "o"
        tag_two(text_file, out)
        fill_decisions(out / "text-decide.xlsx", out / "text-decide-key.json",
                       truth=lambda w: "A")
        assert run(["decide", out / "text-decide.xlsx"]).exit_code == 0
        digest = sha(out / "text-final.xlsx")
        second = run(["decide", out / "text-decide.xlsx"])
        assert second.exit_code == 1 and "--replace" in second.output
        assert sha(out / "text-final.xlsx") == digest
        third = run(["decide", out / "text-decide.xlsx", "--replace"])
        assert third.exit_code == 0

    def test_open_rows_can_be_filled_later_with_replace(self, provider, text_file, tmp_path):
        out = tmp_path / "o"
        tag_two(text_file, out)
        decide, key = out / "text-decide.xlsx", out / "text-decide-key.json"
        fill_decisions(decide, key, truth=lambda w: "A", leave_open=2)
        first = run(["decide", decide])
        assert "2 open" in first.output and "--replace" in first.output
        fill_decisions(decide, key, truth=lambda w: "A")
        last = run(["decide", decide, "--replace"])
        assert "0 open" in last.output
        sources = [r[5] for r in read_rows(out / "text-final.xlsx")[1:]]
        assert "open" not in sources


class TestWhatTheTextMayBe:
    def test_wrong_encoding_stops_before_a_call(self, provider, tmp_path):
        path = tmp_path / "alt.txt"
        path.write_bytes("Dô sprach schöne\nwort".encode("cp1252"))
        result = tag_two(path, tmp_path / "o")
        assert result.exit_code == 1
        assert "not saved as UTF-8" in result.output and "line 1" in result.output
        assert provider.calls == []

    def test_utf16_with_bom_is_read(self, provider, tmp_path):
        path = tmp_path / "u16.txt"
        path.write_bytes(b"\xff\xfe" + "Dô ſprach der rîter.".encode("utf-16-le"))
        result = tag_two(path, tmp_path / "o")
        assert result.exit_code == 0, result.output
        rows = read_rows(tmp_path / "o" / "u16-tagged.xlsx")
        assert [r[2] for r in rows[1:]] == ["Dô", "ſprach", "der", "rîter", "."]

    @pytest.mark.parametrize("content", [b"", b"  \n\n", "... ,, 12".encode()])
    def test_text_without_words_is_refused(self, provider, tmp_path, content):
        path = tmp_path / "leer.txt"
        path.write_bytes(content)
        result = tag_two(path, tmp_path / "o")
        assert result.exit_code == 1
        assert "has no words to tag" in result.output
        assert provider.calls == []

    def test_a_question_mark_in_a_word_is_a_warning_not_a_stop(
        self, provider, tmp_path
    ):
        path = tmp_path / "frage.txt"
        path.write_text("Dô ſprach wi?t der rîter\n", encoding="utf-8")
        result = tag_two(path, tmp_path / "o")
        assert result.exit_code == 0, result.output
        assert "Warning: 1 word with a '?'" in result.output and "wi?t (line 1)" in result.output

    def test_two_files_with_one_name_are_refused(self, provider, tmp_path):
        a, b = tmp_path / "a" / "text.txt", tmp_path / "b" / "text.txt"
        for p in (a, b):
            p.parent.mkdir()
            p.write_text("eins zwei", encoding="utf-8")
        result = run(["tag", a, b, "--models", MODELS, "--out", tmp_path / "o", "--yes"])
        assert result.exit_code == 1 and "same name" in result.output

    def test_two_files_are_both_tagged(self, provider, tmp_path):
        files = []
        for name in ("erste", "zweite"):
            p = tmp_path / f"{name}.txt"
            p.write_text(f"Dô ſprach {name} der rîter.", encoding="utf-8")
            files.append(p)
        result = run(["tag", *files, "--models", MODELS, "--out", tmp_path / "o", "--yes"])
        assert result.exit_code == 0, result.output
        for name in ("erste", "zweite"):
            assert (tmp_path / "o" / f"{name}-tagged.xlsx").exists()

    def test_models_agree_gives_no_decision_table(self, provider, text_file, tmp_path):
        provider.rules = {}
        result = tag_two(text_file, tmp_path / "o")
        assert result.exit_code == 0, result.output
        assert "nothing to decide" in result.output
        assert not (tmp_path / "o" / "text-decide.xlsx").exists()
        assert not (tmp_path / "o" / "text-decide-key.json").exists()


def long_text(words: int) -> str:
    return "\n".join(
        " ".join(f"wort{n}" + ("." if n % 9 == 0 else "") for n in range(start, min(start + 12, words)))
        for start in range(0, words, 12)
    )


class TestStopAndGoOn:
    def test_a_stop_after_piece_one_goes_on_without_a_second_request(
        self, provider, tmp_path
    ):
        path = tmp_path / "lang.txt"
        path.write_text(long_text(3100), encoding="utf-8")
        out = tmp_path / "o"
        state = {"down": True}

        def fail(model, forms):
            return state["down"] and model == "ma" and "wort1600" in forms

        provider.fail = fail
        first = tag_two(path, out)
        print(first.output)
        assert first.exit_code == 1
        assert "groq:ma failed on piece 2 of 3" in first.output
        assert "1 of 3 saved. Run the same command again to go on." in first.output
        assert not (out / "lang-tagged.xlsx").exists()
        assert len(provider.calls_for("ma")) == 1
        piece_one = provider.calls_for("ma")[0]

        state["down"] = False
        second = tag_two(path, out)
        print(second.output)
        assert second.exit_code == 0, second.output
        assert "piece 1 of 3 (" in second.output and "saved from before" in second.output
        ma_calls = provider.calls_for("ma")
        assert ma_calls.count(piece_one) == 1  # piece one was never asked twice
        assert len(ma_calls) == 3
        assert len(provider.calls_for("mb")) == 3
        rows = read_rows(out / "lang-tagged.xlsx")
        assert len([r for r in rows[1:] if r[4]]) == 3100

    def test_ctrl_c_says_how_to_go_on_and_keeps_finished_pieces(self, provider, tmp_path):
        path = tmp_path / "lang.txt"
        path.write_text(long_text(3100), encoding="utf-8")
        out = tmp_path / "o"

        def interrupt(model, forms):
            if "wort1600" in forms:
                raise KeyboardInterrupt
            return False

        provider.fail = interrupt
        first = tag_two(path, out)
        assert first.exit_code == 130
        assert "Stopped. Run the same command again to go on" in first.output
        assert not (out / "lang-tagged.xlsx").exists()
        provider.fail = None
        assert tag_two(path, out).exit_code == 0
        assert len([c for c in provider.calls_for("ma")]) == 3

    def test_a_changed_word_asks_only_its_own_piece_again(self, provider, tmp_path):
        path = tmp_path / "lang.txt"
        path.write_text(long_text(3100), encoding="utf-8")
        out = tmp_path / "o"
        assert tag_two(path, out).exit_code == 0
        assert len(provider.calls) == 6
        for p in out.glob("lang-*"):
            p.unlink()  # the researcher moved the tables away

        path.write_text(long_text(3100).replace("wort2500", "wortÄnderung", 1),
                        encoding="utf-8")
        result = tag_two(path, out)
        assert result.exit_code == 0, result.output
        new_calls = provider.calls[6:]
        assert len(new_calls) == 2  # the piece with the word, once per model
        assert all("wortÄnderung" in forms for _, forms in new_calls)
        assert {model for model, _ in new_calls} == {"ma", "mb"}

    def test_everything_saved_sends_nothing_and_says_so(self, provider, text_file, tmp_path):
        out = tmp_path / "o"
        assert tag_two(text_file, out).exit_code == 0
        for p in out.glob("text-*"):
            p.unlink()
        calls = len(provider.calls)
        result = run(["tag", text_file, "--models", MODELS, "--out", out])  # no --yes needed
        assert result.exit_code == 0, result.output
        assert "No text is sent." in result.output
        assert len(provider.calls) == calls


class TestExcelKeepsText:
    def test_words_that_look_like_formulas_stay_text(self, provider, tmp_path):
        path = tmp_path / "formel.txt"
        path.write_text("Dô ſprach =ab +x @y -z vil\nſprach =ab +x @y\n", encoding="utf-8")
        out = tmp_path / "o"
        assert tag_two(path, out).exit_code == 0
        for name in ("formel-tagged.xlsx", "formel-decide.xlsx", "formel-final.xlsx"):
            if name == "formel-final.xlsx":
                fill_decisions(out / "formel-decide.xlsx", out / "formel-decide-key.json",
                               truth=lambda w: "A")
                assert run(["decide", out / "formel-decide.xlsx"]).exit_code == 0
            with zipfile.ZipFile(out / name) as z:
                sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
            assert "<f>" not in sheet and "<f " not in sheet
        rows = read_rows(out / "formel-tagged.xlsx")
        assert [r[2] for r in rows[1:]][2:9] == ["=", "ab", "+", "x", "@", "y", "-"]
        decide = read_records(out / "formel-decide.xlsx")
        assert any(r["before"].startswith("=ab") or r["after"].startswith("=ab")
                   or "=ab" in r["before"] for r in decide)


class TestWhereTheTablesGo:
    def test_next_to_the_text_not_into_the_current_folder(self, provider, tmp_path, monkeypatch):
        here, texts = tmp_path / "program", tmp_path / "my texts"
        here.mkdir()
        texts.mkdir()
        (texts / "brief.txt").write_text(TEXT, encoding="utf-8")
        monkeypatch.chdir(here)
        result = run(["tag", "../my texts/brief.txt", "--models", MODELS, "--yes"])
        assert result.exit_code == 0, result.output
        assert (texts / "tagged" / "brief-tagged.xlsx").is_file()
        assert list(here.iterdir()) == []
        # the command to copy works from any folder, also with a space in the path
        assert f'uv run mhd-bench decide "{texts.resolve() / "tagged" / "brief-decide.xlsx"}"' in result.output

    def test_texts_in_two_folders_need_out(self, provider, tmp_path):
        files = []
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
            files.append(tmp_path / name / f"{name}.txt")
            files[-1].write_text(TEXT, encoding="utf-8")
        result = run(["tag", *files, "--models", MODELS, "--yes"])
        assert result.exit_code == 1 and "--out" in result.output
        assert provider.calls == []
        assert run(["tag", *files, "--models", MODELS, "--yes", "--out", tmp_path / "o"]).exit_code == 0


def test_a_local_model_gets_short_pieces():
    from mhd_pos_benchmark.modelspec import parse_model_specs
    from mhd_pos_benchmark.tagging import piece_limit

    assert piece_limit(parse_model_specs("claude:opus,codex:x")) == 1500
    assert piece_limit(parse_model_specs("claude:opus,ollama:x")) == 200


def test_a_local_model_is_saved_every_200_words(provider, tmp_path):
    text = tmp_path / "lang.txt"
    text.write_text("\n".join("wort " * 10 for _ in range(45)), encoding="utf-8")
    result = run(["tag", text, "--models", "ollama:ma", "--yes"])
    assert result.exit_code == 0, result.output
    assert "450 words to tag in 3 pieces" in result.output


@pytest.mark.parametrize("message, expected", [
    ("Request timed out.", "groq:ma did not answer in time."),
    ("Error code: 404 - model_not_found", "Check the spelling."),
])
def test_a_failure_is_explained_in_plain_words(provider, text_file, tmp_path, message, expected):
    def fail(model, forms):
        raise RuntimeError(message)

    provider.fail = fail
    result = run(["tag", text_file, "--models", "groq:ma", "--yes", "--out", tmp_path / "o"])
    assert result.exit_code == 1
    assert "groq:ma failed on piece 1 of 1. " in result.output and expected in result.output
    assert "0 of 1 saved." in result.output
    assert "attempt 1" not in result.output
