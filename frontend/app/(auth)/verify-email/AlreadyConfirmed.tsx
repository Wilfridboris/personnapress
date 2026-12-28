import Link from "next/link";
import { withLoginReturn } from "@/lib/loginReturn";

/** The way on for someone who confirmed earlier: no new email comes for a confirmed address. */
export function AlreadyConfirmed({ returnKey }: { returnKey?: string }) {
  return (
    <p className="mt-6 text-sm text-graphite">
      Already confirmed your email?{" "}
      <Link
        href={withLoginReturn("/login", returnKey)}
        className="text-ink underline underline-offset-2 hover:no-underline"
      >
        Log in.
      </Link>
    </p>
  );
}
