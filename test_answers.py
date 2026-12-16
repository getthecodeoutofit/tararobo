"""Offline answer and retrieval tests. Groq responses are simulated."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import rag_utils as rag

with patch.dict("os.environ", {"GROQ_API_KEY": "offline-test"}):
    import llm


def event(text):
    delta = SimpleNamespace(content=text, reasoning="internal")
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.create = self.enterContext(patch.object(llm.client.chat.completions, "create"))
        self.retrieve = self.enterContext(patch.object(llm, "retrieve", return_value=[]))
        self.history = []
        self.spoken = []

    def stream(self, events):
        response = Mock()
        response.__iter__ = Mock(return_value=iter(events))
        self.create.return_value = response
        return response

    def ask(self, question="How far?", **kwargs):
        return llm.ask_llm(question, self.history, on_sentence=self.spoken.append, **kwargs)

    def test_sentence_plays_before_next_fragment_and_full_turn_saved_once(self):
        def events():
            yield SimpleNamespace(choices=[])
            yield event(None)
            yield event(" Ask Dr. River about the 3.")
            yield event("5 km walk. ")
            self.assertEqual(self.spoken, ["Ask Dr. River about the 3.5 km walk."])
            yield event("Walk north! Last fragment")
        response = self.stream(events())
        answer = self.ask("How far far?")
        self.assertEqual(answer, "Ask Dr. River about the 3.5 km walk. Walk north! Last fragment")
        self.assertEqual(self.spoken, ["Ask Dr. River about the 3.5 km walk.", "Walk north!",
                                       "Last fragment"])
        self.assertEqual(self.history, [{"question": "How far?", "answer": answer}])
        response.close.assert_called_once()
        self.assertTrue(self.create.call_args.kwargs["stream"])

    def test_first_natural_pause_preserves_digits(self):
        self.stream([event("For help at service desk 4, "),
                     event("go to the main hall, then turn left, past the map.")])
        self.ask()
        self.assertEqual(self.spoken, ["For help at service desk 4, go to the main hall,",
                                       "then turn left, past the map."])

    def test_no_content_gives_one_spoken_fallback(self):
        self.stream([event(None), event("   ")])
        self.assertEqual(self.ask(), llm.FALLBACK_NO_ANSWER)
        self.assertEqual(self.spoken, [llm.FALLBACK_NO_ANSWER])

    def test_repeat_and_more_detail(self):
        turn = {"question": "Which way?", "answer": "Turn left. Then right."}
        self.history.append(turn)
        self.assertEqual(self.ask("repeat that"), turn["answer"])
        self.assertEqual(self.spoken, [turn["answer"]])
        self.create.assert_not_called()
        self.retrieve.assert_not_called()
        self.stream([event("Follow the markers.")])
        self.assertEqual(self.ask("tell me more"), "Follow the markers.")
        self.retrieve.assert_called_once_with("Which way?", k=6, debug=False)
        self.assertEqual(len(self.history), 2)
        self.assertEqual(self.spoken[-1], self.history[-1]["answer"])

    def test_cancel_before_or_during_request(self):
        self.assertEqual(self.ask(active=lambda: False), "")
        self.create.assert_not_called()
        self.retrieve.assert_not_called()
        response = self.stream([event("Hello! No more. "), event("Done.")])
        self.assertEqual(self.ask(active=lambda: not self.spoken), "")
        self.assertEqual(self.spoken, ["Hello!"])
        self.assertEqual(self.history, [])
        response.close.assert_called_once()

    def test_network_failure_does_not_store_partial_answer(self):
        def events():
            yield event("Half")
            raise ConnectionError()
        response = self.stream(events())
        with self.assertRaises(ConnectionError):
            self.ask()
        response.close.assert_called_once()
        self.assertEqual((self.history, self.spoken), ([], []))

    def test_legacy_nonstreaming_call_uses_history(self):
        self.history.append({"question": "Where?", "answer": "North."})
        self.create.return_value.choices = [SimpleNamespace(message=SimpleNamespace(content=" Up. "))]
        self.assertEqual(llm.ask_llm("And next?", self.history), "Up.")
        params = self.create.call_args.kwargs
        self.assertFalse(params["stream"])
        self.assertEqual(params["messages"][-2], {"role": "assistant", "content": "North."})
        self.assertEqual(self.history[-1]["answer"], "Up.")


class RetrievalTests(unittest.TestCase):
    def test_cache_hit_and_same_size_change(self):
        def compile_fixture(documents):
            return [documents[0][1].decode()], ["sample.txt"], [], {}
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(rag, "_CACHE", Path(temp, "cache.json")), \
             patch.object(rag, "_compile", side_effect=compile_fixture) as compile_index:
            documents = [("sample.txt", b"red")]
            rag._load_or_compile(documents)
            self.assertEqual(rag._load_or_compile(documents)[0], ["red"])
            compile_index.assert_called_once()
            self.assertEqual(rag._load_or_compile([("sample.txt", b"tan")])[0], ["tan"])
            self.assertEqual(compile_index.call_count, 2)
            self.assertEqual(rag._CACHE.stat().st_mode & 0o077, 0)

    def test_normalized_weights_and_bigrams(self):
        terms = {"paper": (1, [0], [1]), "paper plane": (2, [1], [1])}
        scores = rag._scores("Paper and plane!", {"and"}, terms, 2)
        self.assertAlmostEqual(scores[0], 1 / 5 ** 0.5)
        self.assertAlmostEqual(scores[1], 2 / 5 ** 0.5)
        self.assertEqual(rag._scores("unknown", set(), terms, 2), [0, 0])


if __name__ == "__main__":
    unittest.main()
