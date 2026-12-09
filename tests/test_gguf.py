import unittest
from pathlib import Path

from automation.gguf import QUANTS, convert_commands, gguf_name, portable_tokenizer_config, readme, resource_problems
from src.make_cards import gguf_line

GB = 10 ** 9


class NamingTests(unittest.TestCase):
    def test_quant_tag_ends_the_file_name(self):
        # `ollama run hf.co/<repo>:Q4_K_M` selects the file whose name ends with the tag
        self.assertEqual(gguf_name("nema-agro", "Q4_K_M"), "nema-agro-Q4_K_M.gguf")


class ResourceTests(unittest.TestCase):
    def test_4b_model_fits_a_cleaned_runner(self):
        self.assertEqual(resource_problems(8 * GB, free_disk=40 * GB, memory=32 * GB), [])

    def test_too_little_disk_and_memory_are_both_named(self):
        problems = resource_problems(18 * GB, free_disk=30 * GB, memory=16 * GB)
        self.assertEqual(len(problems), 2)
        self.assertIn("disk", problems[0])
        self.assertIn("RAM + swap", problems[1])


class ConvertTests(unittest.TestCase):
    def test_bf16_first_then_one_quantize_per_size(self):
        cmds = convert_commands(Path("/l"), Path("/w"), "nema-agro", "py")
        self.assertEqual(cmds[0][:2], ["py", str(Path("/l/convert_hf_to_gguf.py"))])
        self.assertIn("bf16", cmds[0])
        self.assertEqual([c[-1] for c in cmds[1:]], list(QUANTS))
        self.assertTrue(all(c[1] == str(Path("/w/nema-agro-bf16.gguf")) for c in cmds[1:]))


class TokenizerConfigTests(unittest.TestCase):
    def test_transformers5_list_becomes_additional_special_tokens(self):
        conf = {"extra_special_tokens": ["<|im_start|>", "<|im_end|>"], "additional_special_tokens": ["<|im_end|>"],
                "tokenizer_class": "TokenizersBackend", "chat_template": "{{ x }}"}
        out = portable_tokenizer_config(conf)
        self.assertNotIn("extra_special_tokens", out)
        self.assertEqual(out["additional_special_tokens"], ["<|im_end|>", "<|im_start|>"])
        self.assertEqual(out["tokenizer_class"], "PreTrainedTokenizerFast")
        self.assertEqual(out["chat_template"], "{{ x }}")
        self.assertIn("extra_special_tokens", conf)  # input left untouched

    def test_transformers4_config_is_unchanged(self):
        conf = {"extra_special_tokens": {"image_token": "<img>"}, "tokenizer_class": "Qwen2Tokenizer"}
        self.assertEqual(portable_tokenizer_config(conf), conf)


class ReadmeTests(unittest.TestCase):
    def setUp(self):
        self.md = readme("u/nema-agro-gguf", "u/nema-agro-lora", "Qwen/Qwen3-4B-Base", "nema-agro", "NEMA-Agro",
                         "apache-2.0", {"Q4_K_M": 2.5 * GB, "Q8_0": 4.3 * GB}, "b6000")

    def test_header_and_commands(self):
        self.assertTrue(self.md.startswith("---\nlicense: apache-2.0\nbase_model: Qwen/Qwen3-4B-Base\n"))
        self.assertIn("ollama run hf.co/u/nema-agro-gguf:Q4_K_M", self.md)
        self.assertIn("llama-cli -hf u/nema-agro-gguf:Q4_K_M", self.md)
        self.assertIn("| `nema-agro-Q8_0.gguf` | Q8_0 | 4.3 GB |", self.md)
        self.assertIn("prompts.md", self.md)

    def test_only_built_files_are_listed(self):
        md = readme("u/r", "u/a", "b", "s", "T", "mit", {"Q8_0": 4 * GB}, "b1")
        self.assertNotIn("Q4_K_M.gguf", md)
        self.assertIn("ollama run hf.co/u/r:Q8_0", md)


class CardLinkTests(unittest.TestCase):
    def test_no_link_until_published(self):
        self.assertEqual(gguf_line({}), "")
        self.assertEqual(gguf_line({"hf_gguf_repo": ""}), "")

    def test_link_when_published(self):
        line = gguf_line({"hf_gguf_repo": "u/nema-agro-gguf"})
        self.assertIn("https://huggingface.co/u/nema-agro-gguf", line)
        self.assertIn("ollama run hf.co/u/nema-agro-gguf:Q4_K_M", line)


if __name__ == "__main__":
    unittest.main()
