import { Composition } from 'remotion';
import { Demo } from './Demo';
import { loadBrandFonts } from './fonts';
import { FORMATS } from './formats';
import { COVER, DemoCover } from './recording/DemoCover';
import { DemoRecording, RECORDING } from './recording/DemoRecording';
import { DURATION, FPS } from './tokens';

loadBrandFonts();

const Master = () => <Demo format="master" />;
const Phone = () => <Demo format="phone" />;

/** The homepage film (16:9 master, 4:5 phone cut) and the fictional recording the clip scene reviews. */
export function Root() {
  return (
    <>
      <Composition
        id="DemoMaster"
        component={Master}
        durationInFrames={DURATION}
        fps={FPS}
        width={FORMATS.master.width}
        height={FORMATS.master.height}
      />
      <Composition
        id="DemoPhone"
        component={Phone}
        durationInFrames={DURATION}
        fps={FPS}
        width={FORMATS.phone.width}
        height={FORMATS.phone.height}
      />
      {/* Rendered by scripts/make-recording.mjs; the seed fingerprints the result. */}
      <Composition
        id="DemoRecording"
        component={DemoRecording}
        durationInFrames={RECORDING.seconds * RECORDING.fps}
        fps={RECORDING.fps}
        width={RECORDING.width}
        height={RECORDING.height}
      />
      <Composition id="DemoCover" component={DemoCover} durationInFrames={1} fps={FPS} width={COVER.width} height={COVER.height} />
    </>
  );
}
