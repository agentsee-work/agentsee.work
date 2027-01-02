#!/usr/bin/env python3
"""The findings at the foot of round three's page (AGE-173), written from the measurements so that the
numbers in the sentences are the numbers in candidates.json, sweep.json and notes_measured.json.

    ../../venv-voice/bin/python make_findings.py        (after candidates.py and sweep3.py)
"""

import json
import sys

import r3lib  # noqa: F401
from build_page import lost_words
from r3lib import HERE, TAGS


def read(name, default=None):
    p = HERE / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def main():
    c = read("candidates.json")
    cands = c["candidates"]
    by = {**c["round_two_originals"], **{x["name"]: x for x in cands}}
    D = [x for x in cands if x["approach"] == "described"]
    f0 = lambda x: x["summary"]["f0_hz"]  # noqa: E731
    btw = lambda x: sum(x["summary"]["between"]) / 2  # noqa: E731
    under = [x for x in D if max(f0(x)) < 145]
    over = [x for x in D if min(f0(x)) > 175]
    inaim = [x for x in D if all(x["summary"]["f0_in_aim"])]
    fem = [x for x in D if btw(x) > 0.75]
    mal = [x for x in D if btw(x) < 0.25]
    mid = [x for x in D if 0.25 <= btw(x) <= 0.75]
    mid_in = [x for x in mid if x in inaim]
    moves = [x for x in D if x["summary"]["pitch_moves_semitones"] > 1.5]
    descs = sorted({x["name"].rsplit("-s", 1)[0] for x in D})
    seeds = sorted({x["seed"] for x in D})
    woman = [x for x in D if x["name"].startswith("contralto")]
    woman_low = [x for x in woman if max(f0(x)) <= 175]

    def hz(name):
        return f"{f0(by[name])[0]} and {f0(by[name])[1]} Hz"

    def seeds_of(desc):
        return ", ".join(
            str(f0(x)[0])
            for x in sorted((x for x in D if x["name"].rsplit("-s", 1)[0] == desc), key=lambda x: x["seed"])
        )

    a = c["anchors"]
    o = c["round_two_originals"]
    sh = [x for x in cands if x["approach"] == "shifted"]
    drift = max(abs(v) for x in sh for v in x["seconds_against_original"].values())
    lag = max(abs(v) for x in cands if "kept_in_time" in x for v in x["kept_in_time"]["lag_after_samples"].values())
    pairs = [
        (by[x["name"]], by[x["name"] + "-w"]) for x in sh if not x["name"].endswith("-w") and x["name"] + "-w" in by
    ]
    d_f0 = max(abs(p["halves"][t]["f0_hz"] - w["halves"][t]["f0_hz"]) for p, w in pairs for t in TAGS)
    d_b = max(abs(p["halves"][t]["between"] - w["halves"][t]["between"]) for p, w in pairs for t in TAGS)
    kept = [x for x in cands if x["kept"]]
    notes = read("notes_measured.json", {})
    sweep = read("sweep.json", {})

    page = []
    page.append(
        "<b>Nobody has listened.</b> Every statement here is a measurement. The aim was a median pitch of 145 to 175 Hz with formants between a "
        "man's and a woman's, and still the noir narrator. The first two can be measured and were; the third cannot."
    )
    page.append(
        f"<b>Asking for it still does not work, from either side.</b> {len(D)} generations from {len(descs)} descriptions (seeds {', '.join(map(str, seeds))}): "
        f"a woman with a low, dark contralto in several wordings and ages, descriptions that name no gender and give a pitch in hertz, and a light man's voice. "
        f"The model gives a man or a woman and little between: {len(under)} came out under 145 Hz in both lines, {len(over)} over 175 Hz, and {len(inaim)} inside the aim in both. "
        f"By formants {len(mal)} sat at this machine's men's, {len(fem)} at its women's and {len(mid)} between, and of those {len(mid)} only {len(mid_in)} was also in the aim by pitch "
        f"(countertenor-s5, {hz('countertenor-s5')}). Of the {len(woman)} generations that asked for a low woman, {len(woman) - len(woman_low)} spoke above 175 Hz in at least one line: "
        f"“low contralto” gets a woman, and usually not a low one; and the one that asked for a detective “played by a British actress with a deep, husky voice” "
        f"got a man at {hz('detective-actress-s5')}. “Around 160 Hz” is not obeyed: alto-160 came out at {seeds_of('alto-160')} Hz (seeds 5 and 31). "
        f"The seed decides more than the words do: the light tenor came out at {seeds_of('tenor-light')} Hz (close, seeds 5, 19, 31) and the countertenor at {seeds_of('countertenor')} Hz."
    )
    page.append(
        f"<b>The halves drift more in the higher voices.</b> Each voice is the close and the opening in one generation, cut at the pause, as in round two. "
        f"In {len(moves)} of the {len(D)} the median pitch moved more than 1.5 semitones between the two, nearly always upwards in the opening, and most of those were the women "
        f"(contralto-radio-s5 went from {f0(by['contralto-radio-s5'])[0]} to {f0(by['contralto-radio-s5'])[1]} Hz). None of those is on the page."
    )
    page.append(
        f"<b>Moving round two's voices does work, by measurement.</b> The three noir voices were raised in pitch with the formants raised separately, by two tools "
        f"(Praat's Change gender, and the WORLD vocoder). Length is kept to the sample (largest difference {drift * 1000:.0f} ms) and each was put back in time with its "
        f"original (the tools move the sound by up to 5 ms; after correction the loudness envelopes line up to within {lag / 48:.0f} ms), so the original's pauses and word times hold and the A/B button switches at the same instant. "
        f"The steps asked for (1.5, 3 and 4.5 semitones with formants 4, 8 and 12% up) reach the aim only for noir-cool, which started highest "
        f"({hz('noir-cool')} to {hz('noir-cool-up4.5-f12')} at 4.5). At 4.5 semitones noir-narrator is at {hz('noir-narrator-up4.5-f12')} and noir-husky at {hz('noir-husky-up4.5-f12')}, "
        f"so two larger steps were added: 6 semitones with 10% and 7.5 with 12%. At 7.5, noir-narrator is at {hz('noir-narrator-up7.5-f12')} and noir-husky at {hz('noir-husky-up7.5-f12')}. "
        f"A move that large is where a pitch shifter is most likely to be heard as one; that is for ears."
    )
    page.append(
        f"<b>Praat or WORLD.</b> Across the {len(pairs)} pairs the two tools differ by at most {d_f0} Hz in median pitch and {d_b:.2f} on the formant scale, and the recognisers "
        f"write the same words for both. Measurement cannot choose between them. The page uses Praat's, which works on the waveform itself, and carries one WORLD twin "
        f"(noir-cool-up4.5-f12-w) to compare by ear."
    )
    page.append(
        "<b>A third route: a new described voice, then moved.</b> Several generations came out right by one measure and wrong by the other, and the same tool puts the other right "
        f"with a small move: the light tenor of seed 5 had the pitch ({hz('tenor-light-s5')}) and a woman's formants, so its formants were lowered 8%; the midnight announcer "
        f"({hz('contralto-announcer-s19')}) likewise, 9%; the husky countertenor of seed 31 had formants already half way at {hz('countertenor-husky-s31')}, so only its pitch was raised, "
        f"5 semitones. Four of these are on the page. One was dropped for losing words (contralto-older-s5 raised 2.5 semitones with formants 11% down: six ordinary words by the strict recogniser)."
    )
    page.append(
        f"<b>The formant measure is rough.</b> A formant tracker must be told where the fifth formant ends, and its answer leans on that: with one ceiling for every voice, a voice "
        f"whose formants had been raised 12% read as 3% up. So the ceiling is chosen per file as the one that gives the smoothest tracks; with that a 12% rise reads as about 10%. "
        f"The scale's ends are this machine's own Kokoro voices saying the same lines: men's spacing {a['A1-close']['men']['dF']} and {a['A2-open']['men']['dF']} Hz "
        f"(close, opening), women's {a['A1-close']['women']['dF']} and {a['A2-open']['women']['dF']} Hz. Round two's noir voices measure at or just below the men "
        f"({', '.join(f'{n} {o[n]["summary"]["between"][0]:+.2f} and {o[n]["summary"]["between"][1]:+.2f}' for n in o)}). Repeat readings of the same voice differ by about 0.1, so 0.45 and 0.55 are the same place."
    )
    base_wrong = {n: o[n]["summary"]["words_wrong"] for n in o}
    cost = [
        max(x["summary"]["words_wrong"][i] - by[x["of"]]["summary"]["words_wrong"][i] for x in kept if x.get("of"))
        for i in (0, 1)
    ]
    page.append(
        "<b>Words.</b> Round two's two recognisers, neither given the script. The forgiving one (Whisper medium) wrote every ordinary word of both lines for "
        f"{sum(1 for x in kept if x['summary']['words_wrong'][0] == 0)} of the {len(kept)} voices on the page and missed one in the other "
        f"{sum(1 for x in kept if x['summary']['words_wrong'][0] == 1)}: “in” for “and” in the two noir-cool voices and the WORLD twin, which round two's noir-cool itself has, and “paskies” for passkeys in two. "
        f"The strict one (Whisper tiny) writes “past keys” for passkeys in nearly every voice here, round two's originals included (their counts: "
        f"{', '.join(f'{n} {v[1]}' for n, v in base_wrong.items())}), and the kept voices have between {min(x['summary']['words_wrong'][1] for x in kept)} and "
        f"{max(x['summary']['words_wrong'][1] for x in kept)}. Against its own source, moving a voice cost at most {cost[1]} more word by the strict recogniser and {cost[0]} by the forgiving one. Names are counted apart: the strict one writes Abrar and Ramsden in "
        "its own ways for most voices, as it did in round two."
    )
    page.append(
        f"<b>Still the noir character?</b> What can be measured of that: the moved round-two voices are the same performances, so their pace and pauses are the originals' "
        f"({o['noir-husky']['halves']['A1-close']['words_per_minute']} to {o['noir-narrator']['halves']['A1-close']['words_per_minute']} words a minute in the close) and the "
        f"spread of their pitch, in semitones, is unchanged. The new described voices on the page speak at "
        f"{min(x['halves']['A1-close']['words_per_minute'] for x in kept if x['approach'] != 'shifted')} to {max(x['halves']['A1-close']['words_per_minute'] for x in kept if x['approach'] != 'shifted')} "
        f"words a minute in the close, inside the noir voices' range, and their lines are {min(x['halves']['A1-close']['seconds'] for x in kept if x['approach'] != 'shifted'):.1f} to "
        f"{max(x['halves']['A1-close']['seconds'] for x in kept if x['approach'] != 'shifted'):.1f} s against the noir voices' "
        f"{c['round_two_noir_seconds']['A1-close']['shortest']:.1f} to {c['round_two_noir_seconds']['A1-close']['longest']:.1f} s. Whether the delivery is dry, level and noir is not a number."
    )
    if notes:
        page.append(
            "<b>The robot's two new notes.</b> B3 and E4 were added because a voice at about 160 Hz sits on E3 (164.8 Hz). Measured in the layers themselves: "
            + "; ".join(f"{k} {v['measured_hz']} Hz ({v['cents_off']:+.1f} cents)" for k, v in notes.items())
            + ". The page opens with the robot round two's noir pick had (E3, saw, wet 0.35): under that voice it was a sixth above the pitch, under these it is on it. "
            "Whether on the voice or above it is better is the first thing to try by ear; the last fixed pick is the same voice with round one's robot an octave above."
        )
    wet_recs = [r for r in sweep.values() if r["setting"]["wet"] > 0 and "lost" in r]
    if wet_recs:
        wet_recs = [r for r in sweep.values() if r["setting"]["wet"] > 0 and "lost" in r]
        n_bases = len({r["setting"]["base"] for r in wet_recs})
        lost = {w: sum(len(lost_words(r, w)) for r in wet_recs) for w in ("tiny", "medium")}
        at = {}
        for r in wet_recs:
            k = r["setting"]["wet"]
            at.setdefault(k, [0, 0])
            at[k][0] += 1
            at[k][1] += bool(lost_words(r, "tiny"))
        by_robot = {}
        for r in wet_recs:
            k = f"{r['setting']['note']} {r['setting']['wave']}"
            by_robot[k] = by_robot.get(k, 0) + len(lost_words(r, "tiny"))
        page.append(
            f"<b>Along the slider.</b> {len(wet_recs)} lines: {n_bases} voices, six robots (E3 saw, E3 phase, B3 saw, E4 saw, E4 phase, E2 saw), wet 0.35, 0.5, 0.75 and 1.0, lens off; "
            f"counted against each voice with no robot. The forgiving recogniser lost {lost['medium']} words in all, the strict one {lost['tiny']}. The strict one lost a word in "
            + ", ".join(f"{100 * v[1] / v[0]:.0f}% of lines at wet {k:g}" for k, v in sorted(at.items()))
            + ". Words lost by the strict one, by robot: "
            + ", ".join(f"{k} {v}" for k, v in sorted(by_robot.items(), key=lambda kv: kv[1]))
            + ". The other eighteen robots on the page were not tried along the slider."
        )
    page.append(
        "<b>Not done.</b> One voice reused across separate lines (so that a close and an opening made at different times match): this model does it only by handing a designed "
        "voice to its voice-cloning sibling, which is not on this machine, and nothing was downloaded; both halves are still one generation cut at the pause. No full seam film was made of any "
        "round-three voice but one test of the close (<code>seam_render3.py</code>). The run along the slider stopped when the graphics card ran out of memory (another job took part of it) "
        "and was not started again, so it covers nine of the fifteen voices. Every voice here speaks seam A's words; seams B and C were not spoken. And when this was written nobody had listened."
    )
    (HERE / "findings.json").write_text(
        json.dumps({"page": page}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"findings.json: {len(page)} findings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
