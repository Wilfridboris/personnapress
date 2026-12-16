// Remotion CLI config for the PersonPress demo film. See https://www.remotion.dev/docs/config
import { Config } from '@remotion/cli/config';

// JPEG frames are smaller and faster; every frame is opaque, so no alpha is needed.
Config.setVideoImageFormat('jpeg');
Config.setJpegQuality(92);
Config.setOverwriteOutput(true);
// Two parallel tabs keep memory modest with the large full-page captures.
Config.setConcurrency(2);
