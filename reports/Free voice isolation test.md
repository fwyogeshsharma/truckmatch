# Free voice isolation: what exists and how it did on our Hindi test (31 Dec 2026)

## What exists
- Ordinary noise removers (RNNoise, GTCRN, DPDFNet, DeepFilterNet, FRCRN) keep every voice, bystanders included.
- Paid voice isolation: Krisp, ai-coustics, NVIDIA Maxine, Sanas.
- **VoxLock** (github.com/arbazsiddiqui/voxlock, Apache-2.0, free): keeps one caller's voice and removes the others.
  - Built into sherpa-onnx 2.0.1+ and has a ready Pipecat filter (`audio_in_filter=VoxLockFilter()`).
  - 27M parameters, 74 MB int8 model. It can take a 3 s voice sample, or find the caller by itself after 4-5 s of talk.
  - Trained on English only (LibriSpeech + AMI) and on full-band audio.
  - Its author reports that it beats Krisp and ai-coustics on the Krisp benchmark (not checked independently).
- Other research models that use a voice sample (TEA-PSE, pDeepFilterNet2) have no released weights. PureVox is released, but it is 48 kHz and unproven.
- Notes: research_notes/Background talk interrupting voice agents/free_voice_isolation.md

## Our test
- **Owner:** 10 typical replies in the male voice and 10 in the female voice.
- **Bystanders:** two at once, talking all the time, using the other gender's voice plus the same voice pitch-shifted.
- **Bystander level:** 12, 6 or 0 dB below the owner.
- **Phone band:** 300-3400 Hz. The full-band rows are for comparison.
- **VoxLock voice sample:** an earlier owner reply, recorded either with the same bystanders ("noisy") or alone ("clean").
- **Owner silent:** a bystander says "हाँ ठीक है भेज दो" or a price.
- Every version was transcribed by our IndicConformer ears.
- Scripts and audio are in the session scratchpad, folder nf/.

Owner words heard (and extra words per turn):

| Bystanders | No filter, phone | VoxLock, phone, noisy sample | VoxLock, phone, clean sample | No filter, full band | VoxLock, full band, clean sample |
|---|---|---|---|---|---|
| 12 dB quieter | 69% (2.1) | 81% (0.8) | 84% (0.7) | 81% (1.6) | 94% (0.7) |
| 6 dB quieter | 51% (2.2) | 61% (1.5) | 66% (1.2) | 66% (2.0) | 86% (1.6) |
| as loud | 19% (3.6) | 26% (3.3) | 34% (1.9) | 28% (4.0) | 62% (3.3) |

- **GTCRN** (a noise remover) changed nothing: 67% / 48% / 17%.
- **DPDFNet** produced near-silence in this setup and was dropped.
- **Owner silent:** the ears still heard bystander words in 5-7 of 8 clips with VoxLock, against 8 of 8 without it. A bystander "yes" was heard in at most 1-2 of 8 either way.
- **CPU, offline, 1 thread:** VoxLock 0.54 s per second of audio, GTCRN 0.06 s. The author gives 0.6-1.1 of a core for live streaming, depending on chunk size.

## What it means
- VoxLock is the only free filter that helps. It gives 10-30 points more owner words and fewer bystander words.
- A clean voice sample helps it.
- Phone-band audio halves its benefit, because it was trained on full-band English.
- It does **not** stop bystander-only talk from coming through, so it does not solve interruptions by itself.
- It does not make a bystander "yes" safe.
- Equal-loudness bystanders are still mostly lost.

## Caveats
- The test voices are synthetic (only two TTS voices), and two bystanders talk non-stop, which is harsher than most real calls.
- Real recordings from our calls are needed before deciding.

## Build-our-own path
- The best route is to fine-tune VoxLock (its training code is in the repo) on Hindi, phone-band mixes: Hindi speech from IndicVoices, Kathbath or GramVaani, plus dhaba and highway noise.
- The author trained on one NVIDIA L4 GPU. Our time and cost are estimates only: about 1-3 weeks of work and tens of rented GPU hours.
- Training a new model from scratch is not worth it.
