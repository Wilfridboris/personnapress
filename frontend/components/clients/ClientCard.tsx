import { Card, CardLink } from "@/components/ui/Card";
import type { ClientListItem } from "@/lib/types";

interface ClientCardProps {
  client: ClientListItem;
}

const BVP_LABELS: Record<string, string> = {
  ready: "VOICE PROFILE READY",
  analyzing: "ANALYZING...",
  incomplete: "PROFILE INCOMPLETE",
};

const BVP_CLASSES: Record<string, string> = {
  ready: "text-success",
  analyzing: "text-graphite font-mono",
  incomplete: "text-graphite",
};

export function ClientCard({ client }: ClientCardProps) {
  return (
    <Card as="article" interactive padding="lg">
      {/* Client cards sit directly under the page H1. */}
      <h2 className="mb-1 break-words text-base font-medium">
        <CardLink href={`/clients/${client.id}`}>{client.name}</CardLink>
      </h2>
      {client.website_url && (
        <p className="text-sm text-graphite mb-1 break-all">{client.website_url}</p>
      )}
      <p
        // While analyzing, this line changes on its own; a status region that
        // is always present announces when it settles (not on first render).
        role="status"
        className={`text-xs uppercase tracking-wider mb-1 ${BVP_CLASSES[client.brand_voice_profile_status] ?? "text-graphite"}`}
      >
        {BVP_LABELS[client.brand_voice_profile_status] ?? "PROFILE INCOMPLETE"}
      </p>
      <p className="text-sm text-graphite">
        {client.campaign_count} campaign{client.campaign_count !== 1 ? "s" : ""}
      </p>
    </Card>
  );
}
