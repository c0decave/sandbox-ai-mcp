// midi-render: a MIDI file rendered to audio with a SoundFont - the toolchain music.
//
//     midi-render IN.mid OUT.wav|.flac|.mp3|.ogg|.opus|.m4a [--soundfont FILE.sf2|.sf3|.dls] [--rate HZ] [--tail S]
//
// The synthesizer is spessasynth_core (SoundFont 2/3 and DLS, reverb and chorus, GM/GS/XG) on the toolchain node;
// its samples go to ffmpeg of this toolchain, which writes OUT in the format of its extension (WAV: 16-bit PCM, MP3:
// LAME VBR quality 2). Default SoundFont: GeneralUser GS 2.0.3 of this toolchain. Nothing is fetched from the network.
// (A name in braces is written with spaces, ${ name }: the recipe's write step fills in names in braces.)
import { readFile, stat } from "node:fs/promises";
import { spawn } from "node:child_process";
import {
    BasicMIDI,
    SoundBankLoader,
    SpessaLog,
    SpessaSynthProcessor,
    SpessaSynthSequencer
} from "spessasynth_core";

const PREFIX = new URL("../../", import.meta.url).pathname;
const USAGE =
    "usage: midi-render IN.mid OUT.wav|.flac|.mp3|.ogg|.opus|.m4a [--soundfont FILE] [--rate HZ] [--tail SECONDS] " +
    "[--quiet]";
const CODECS = {
    ".wav": ["-c:a", "pcm_s16le"],
    ".flac": ["-c:a", "flac"],
    ".mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
    ".opus": ["-c:a", "libopus", "-b:a", "160k"],
    ".m4a": ["-c:a", "aac", "-b:a", "192k"]
};

function fail(text) {
    process.stderr.write(`midi-render: ${ text }\n`);
    process.exit(2);
}

function parse(argv) {
    const opts = {
        soundfont: `${PREFIX}share/soundfonts/default.sf2`,
        rate: 44100,
        tail: 2,
        quiet: false,
        files: []
    };
    for (let i = 0; i < argv.length; i++) {
        const arg = argv[i];
        const value = () => {
            if (i + 1 >= argv.length) fail(`${ arg } needs a value\n${USAGE}`);
            return argv[++i];
        };
        if (arg === "-h" || arg === "--help") {
            process.stdout.write(`${USAGE}\n`);
            process.exit(0);
        } else if (arg === "--soundfont" || arg === "-s") opts.soundfont = value();
        else if (arg === "--rate" || arg === "-r") opts.rate = Number(value());
        else if (arg === "--tail") opts.tail = Number(value());
        else if (arg === "--quiet" || arg === "-q") opts.quiet = true;
        else if (arg.startsWith("-") && arg !== "-") fail(`unknown option ${ arg }\n${USAGE}`);
        else opts.files.push(arg);
    }
    if (opts.files.length !== 2) fail(USAGE);
    if (!Number.isInteger(opts.rate) || opts.rate < 8000 || opts.rate > 192000)
        fail("--rate is a whole number of Hz between 8000 and 192000");
    if (!(opts.tail >= 0 && opts.tail <= 60)) fail("--tail is between 0 and 60 seconds");
    return opts;
}

function arrayBuffer(buffer) {
    // A small file's Buffer is a view into a shared pool: only its own bytes.
    return buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength);
}

const opts = parse(process.argv.slice(2));
const [input, output] = opts.files;
const extension = output.slice(output.lastIndexOf(".")).toLowerCase();
if (!CODECS[extension]) fail(`${ output }: the output is one of ${Object.keys(CODECS).join(" ")}`);
for (const file of [input, opts.soundfont]) {
    try {
        if (!(await stat(file)).isFile()) fail(`${ file }: not a file`);
    } catch {
        fail(`${ file }: no such file`);
    }
}

SpessaLog.setLogLevel(false, false, false);
let midi;
try {
    midi = BasicMIDI.fromArrayBuffer(arrayBuffer(await readFile(input)));
} catch (error) {
    fail(`${ input }: not a MIDI file this reads (${error?.message ?? error})`);
}
if (!(midi.duration > 0)) fail(`${ input }: holds no notes`);
let bank;
try {
    bank = SoundBankLoader.fromArrayBuffer(arrayBuffer(await readFile(opts.soundfont)));
} catch (error) {
    fail(`${opts.soundfont}: not a SoundFont (sf2, sf3) or DLS file this reads (${error?.message ?? error})`);
}
const synth = new SpessaSynthProcessor(opts.rate, { eventsEnabled: false });
synth.soundBankManager.addSoundBank(bank, "main");
await synth.ready;
synth.setSystemParameter("autoAllocateVoices", true);
const sequencer = new SpessaSynthSequencer(synth);
sequencer.loadNewSongList([midi]);
sequencer.play();

const ffmpeg = spawn(
    `${PREFIX}ffmpeg/bin/ffmpeg`,
    ["-hide_banner", "-loglevel", "error", "-y", "-f", "f32le", "-ar", String(opts.rate), "-ac", "2", "-i", "pipe:0",
        ...CODECS[extension], output],
    { stdio: ["pipe", "inherit", "inherit"] }
);
const finished = new Promise((resolve) => ffmpeg.on("close", (code) => resolve(code)));
ffmpeg.stdin.on("error", () => {}); // ffmpeg ended early: its exit status says why

const total = Math.ceil(opts.rate * (midi.duration + opts.tail));
const QUANTUM = 128; // samples between the sequencer's ticks (modulators, LFOs)
const BLOCK = QUANTUM * 64;
const left = new Float32Array(BLOCK);
const right = new Float32Array(BLOCK);
let done = 0;
let reported = 0;
const started = performance.now();
while (done < total) {
    const count = Math.min(BLOCK, total - done);
    left.fill(0, 0, count);
    right.fill(0, 0, count);
    for (let offset = 0; offset < count; offset += QUANTUM) {
        sequencer.processTick();
        synth.process(left, right, offset, Math.min(QUANTUM, count - offset));
    }
    const interleaved = new Float32Array(count * 2);
    for (let i = 0; i < count; i++) {
        interleaved[2 * i] = left[i];
        interleaved[2 * i + 1] = right[i];
    }
    if (!ffmpeg.stdin.write(Buffer.from(interleaved.buffer))) {
        await new Promise((resolve) => {
            ffmpeg.stdin.once("drain", resolve);
            ffmpeg.once("close", resolve);
        });
    }
    if (ffmpeg.exitCode !== null) break;
    done += count;
    if (!opts.quiet && process.stderr.isTTY && done - reported >= opts.rate * 10) {
        reported = done;
        process.stderr.write(`\rmidi-render: ${(done / opts.rate).toFixed(0)} / ${(total / opts.rate).toFixed(0)} s`);
    }
}
ffmpeg.stdin.end();
const code = await finished;
if (code !== 0) fail(`ffmpeg could not write ${ output } (exit ${ code })`);
if (!opts.quiet) {
    const seconds = (performance.now() - started) / 1000;
    process.stderr.write(
        `${process.stderr.isTTY ? "\r" : ""}midi-render: ${ output }: ${(total / opts.rate).toFixed(1)} s of audio at ` +
            `${opts.rate} Hz in ${seconds.toFixed(1)} s (SoundFont ${opts.soundfont.slice(opts.soundfont.lastIndexOf("/") + 1)})\n`
    );
}
