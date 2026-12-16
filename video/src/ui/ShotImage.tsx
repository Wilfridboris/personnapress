import { getStaticFiles, Img, staticFile } from 'remotion';
import type { Rect, Stage } from '../camera';
import { color, font } from '../tokens';

let cache: { count: number; names: Set<string> } | null = null;

/**
 * True when `public/<file>` exists (Studio and render both see the public
 * folder). The name set is rebuilt whenever the file count changes, so a
 * capture taken while Studio is open shows up without a restart.
 */
export function hasStatic(file: string): boolean {
  const files = getStaticFiles();
  if (!cache || cache.count !== files.length) {
    cache = { count: files.length, names: new Set(files.map((f) => f.name.replace(/\\/g, '/'))) };
  }
  return cache.names.has(file);
}

type Props = {
  file: string;
  stage: Stage;
  /** Labelled boxes the placeholder draws so the framing reads before a capture exists. */
  targets?: { label: string; r: Rect }[];
};

/**
 * A capture of the real app, drawn at its CSS size. Until the file exists in
 * `public/shots/` (run `npm run capture`), a clearly marked placeholder of
 * the same size stands in, so the timeline previews and renders now.
 */
export function ShotImage({ file, stage, targets = [] }: Props) {
  if (hasStatic(file)) {
    return (
      <Img
        src={staticFile(file)}
        style={{ position: 'absolute', left: 0, top: 0, width: stage.w, height: stage.h, display: 'block' }}
      />
    );
  }
  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        width: stage.w,
        height: stage.h,
        backgroundColor: color.paperDeep,
        backgroundImage: `repeating-linear-gradient(0deg, ${color.border} 0 1px, transparent 1px 80px), repeating-linear-gradient(90deg, ${color.border} 0 1px, transparent 1px 80px)`,
        fontFamily: font.body,
        color: color.graphite,
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          position: 'absolute',
          left: 24,
          top: 24,
          padding: '10px 14px',
          background: color.white,
          border: `1.5px dashed ${color.graphite}`,
          fontSize: 15,
          lineHeight: 1.4,
        }}
      >
        <div style={{ fontWeight: 700 }}>Placeholder: {file.replace(/^shots\//, '')}</div>
        <div>
          {stage.w} x {stage.h} CSS px. Run npm run capture (see README.md).
        </div>
      </div>
      {targets.map((t) => (
        <div
          key={t.label}
          style={{
            position: 'absolute',
            left: t.r.x,
            top: t.r.y,
            width: t.r.w,
            height: t.r.h,
            boxSizing: 'border-box',
            border: `1.5px dashed ${color.graphite}`,
            background: 'rgba(255,255,255,0.6)',
            padding: '4px 10px',
            fontSize: 13,
            fontWeight: 600,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
          }}
        >
          {t.label}
        </div>
      ))}
    </div>
  );
}
