import Image from "next/image";

/**
 * The poster screenshot, contained in its frame so no edge of the screenshot
 * is cut off. Preloaded only when it is the hero's largest image (no video).
 */
export function HeroDemoPoster({
  posterSrc,
  posterAlt,
  preload = false,
}: {
  posterSrc: string;
  posterAlt: string;
  preload?: boolean;
}) {
  return (
    <Image
      src={posterSrc}
      alt={posterAlt}
      fill
      preload={preload}
      sizes="(max-width: 1152px) 100vw, 1104px"
      className="object-contain"
    />
  );
}
