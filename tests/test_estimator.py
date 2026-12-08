from __future__ import annotations

import unittest

from tokencut.estimator import estimate_bytes, estimate_tokens


class TestEstimator(unittest.TestCase):
    def test_empty_inputs(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_bytes(b""), 0)

    def test_plain_english_prose(self) -> None:
        text = "The quick brown fox jumps over the lazy dog."
        tokens = estimate_tokens(text)
        # cl100k/o200k tokenizes this sentence into 10 tokens.
        self.assertGreaterEqual(tokens, 8)
        self.assertLessEqual(tokens, 13)

    def test_contractions_and_numbers(self) -> None:
        text = "It's 2026 and we've processed 1234567 items."
        tokens = estimate_tokens(text)
        self.assertGreaterEqual(tokens, 10)
        self.assertLessEqual(tokens, 16)

    def test_code_snippet(self) -> None:
        code = (
            "def compute_total_price(items: list[dict[str, float]]) -> float:\n"
            "    total = 0.0\n"
            "    for item in items:\n"
            "        total += item.get('price', 0.0) * item.get('qty', 1)\n"
            "    return round(total, 2)\n"
        )
        tokens = estimate_tokens(code)
        # Roughly 40-65 tokens in cl100k/o200k.
        self.assertGreaterEqual(tokens, 35)
        self.assertLessEqual(tokens, 75)

    def test_camel_and_snake_case_split(self) -> None:
        short_word = estimate_tokens("hello")
        long_ident = estimate_tokens("getUserAuthenticationTokenPayload")
        snake_ident = estimate_tokens("user_authentication_token_payload")
        self.assertEqual(short_word, 1)
        self.assertGreater(long_ident, 3)
        self.assertGreater(snake_ident, 3)

    def test_non_ascii_scripts(self) -> None:
        cjk = estimate_tokens("这是一个用于测试令牌计数器的句子")
        cyrillic = estimate_tokens("Привет мир, проверка оценки токенов")
        emoji = estimate_tokens("🚀🔥✨")
        self.assertGreaterEqual(cjk, 8)
        self.assertGreaterEqual(cyrillic, 8)
        self.assertGreaterEqual(emoji, 4)

    def test_estimate_bytes_handles_invalid_utf8(self) -> None:
        raw = b"hello world \xff\xfe"
        self.assertGreaterEqual(estimate_bytes(raw), 2)


if __name__ == "__main__":
    unittest.main()
