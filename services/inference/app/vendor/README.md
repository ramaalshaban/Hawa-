# Vendored code (unmodified)

Text front end of the Arabic voice, copied from the Hugging Face Space
[oddadmix/tiny-voca-arabic](https://huggingface.co/spaces/oddadmix/tiny-voca-arabic) at commit `64e3e2ae08f7553c38f280a58f05b955a0c296f4`.

| Folder | What | License |
| --- | --- | --- |
| `tiny_voca_ar` | diacritized Arabic -> phonemes | Apache-2.0 |
| `catt_tashkeel` | [CATT](https://github.com/abjadai/catt), adds diacritics | Apache-2.0 (`utils.py`: see its header) |

The weights are not in git: `python scripts/download_models.py --tts-only` puts them in `data/models/tts`.
