from audiobook import engines
from audiobook.llm import LLM, MlxLLM, ServerLLM
from audiobook.prep import make_llm


class Echo(LLM):
    calls = 0

    def _generate(self, messages):
        Echo.calls += 1
        return "<think>hmm</think>\n " + messages[-1]["content"].upper()


def test_complete_strips_think_and_caches_on_disk(tmp_path):
    cache = tmp_path / ".cache" / "llm.json"
    msgs = [{"role": "user", "content": "привет"}]
    Echo.calls = 0
    assert Echo("m", cache).complete(msgs) == "ПРИВЕТ"
    assert Echo("m", cache).complete(msgs) == "ПРИВЕТ"  # fresh instance, read from disk
    assert Echo.calls == 1
    Echo("other-model", cache).complete(msgs)  # the model is part of the key
    assert Echo.calls == 2


def test_make_llm_runs_in_process_unless_a_server_is_given():
    assert isinstance(make_llm(None, "repo/model", False, None), MlxLLM)
    assert isinstance(make_llm("http://localhost:1234/v1", "m", False, None), ServerLLM)


def test_llm_shares_the_single_mlx_slot(monkeypatch):
    monkeypatch.setattr(engines, "_loaded", None)
    monkeypatch.setattr(engines, "unload_models", lambda: setattr(engines, "_loaded", None))
    loads = []

    def loader(model_id):
        loads.append(model_id)
        return f"weights:{model_id}"

    assert engines.load_mlx_model("llm", loader) == "weights:llm"
    assert engines.load_mlx_model("llm", loader) == "weights:llm"
    engines.load_mlx_model("tts", loader)  # a TTS model evicts the LLM...
    engines.load_mlx_model("llm", loader)  # ...which reloads when prep needs it again
    assert loads == ["llm", "tts", "llm"]
