import { NextResponse } from "next/server";

/**
 * The page of an earlier release verified here, on load. It now sends a POST to
 * the API after a click; a page still open from before shows this message.
 */
export function GET() {
  return NextResponse.json(
    { detail: { error: { code: "GONE", message: "Reload this page to confirm your email." } } },
    { status: 410 },
  );
}
