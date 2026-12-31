/**
 * One source for plan names, prices, descriptions and limits on the public
 * pages. The homepage pricing summary, the homepage JSON-LD and `/pricing`
 * all read from here, so a price or a limit cannot drift between them.
 *
 * Clipping allowances live in `lib/plans/clippingAllowances.ts`; `/pricing`
 * adds them to its cards, the homepage does not show them (the backend marks
 * them as placeholders).
 */

export type PlanId = "starter" | "growth" | "agency";

/** A count per month, or "unlimited". */
export type PlanLimit = number | "unlimited";

export interface PlanLimits {
  clients: number;
  campaignsPerMonth: PlanLimit;
  roadmapsPerMonth: PlanLimit;
  imagesPerMonth: number;
}

export interface Plan {
  id: PlanId;
  name: string;
  /** Monthly price in USD. */
  price: number;
  description: string;
  limits: PlanLimits;
  mostPopular?: boolean;
}

export const PLANS: readonly Plan[] = [
  {
    id: "starter",
    name: "Starter",
    price: 29,
    description: "For individuals getting started with AI content automation.",
    limits: { clients: 2, campaignsPerMonth: 10, roadmapsPerMonth: 1, imagesPerMonth: 10 },
  },
  {
    id: "growth",
    name: "Growth",
    price: 49,
    description: "For businesses that publish weekly.",
    limits: { clients: 5, campaignsPerMonth: 30, roadmapsPerMonth: 4, imagesPerMonth: 30 },
    mostPopular: true,
  },
  {
    id: "agency",
    name: "Agency",
    price: 149,
    description: "For agencies managing multiple client voices.",
    limits: { clients: 20, campaignsPerMonth: "unlimited", roadmapsPerMonth: "unlimited", imagesPerMonth: 100 },
  },
];

export const PRICE_CURRENCY = "USD";
export const TRIAL_DAYS = 14;
/** The trial runs on the limits of this plan. */
export const TRIAL_PLAN_ID: PlanId = "growth";

export function getPlan(id: PlanId): Plan {
  const plan = PLANS.find((p) => p.id === id);
  if (!plan) throw new Error(`Unknown plan: ${id}`);
  return plan;
}

export const LOWEST_PRICE = Math.min(...PLANS.map((p) => p.price));
export const HIGHEST_PRICE = Math.max(...PLANS.map((p) => p.price));

/** Every publishing destination, in one line. */
export const PUBLISHING_LINE =
  "Publishing to WordPress, Webflow, GitHub Pages, LinkedIn, X, Instagram, Facebook, Threads and YouTube";

/** Features every plan includes, in the order the pages list them. */
export const SHARED_FEATURES: readonly string[] = [
  PUBLISHING_LINE,
  "Brand voice profiles",
  "Content calendar",
  "Scheduled publishing",
  "Headless blog API",
];

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

function limitLine(value: PlanLimit, one: string, many: string, suffix: string): string {
  if (value === "unlimited") return `Unlimited ${many}`;
  return `${plural(value, one, many)} ${suffix}`;
}

/** One plan as a schema.org Offer, billed monthly. The homepage and `/pricing` JSON-LD both use it. */
export function planOfferJsonLd(plan: Plan) {
  const price = String(plan.price);
  return {
    "@type": "Offer",
    name: plan.name,
    description: plan.description,
    price,
    priceCurrency: PRICE_CURRENCY,
    priceSpecification: {
      "@type": "UnitPriceSpecification",
      price,
      priceCurrency: PRICE_CURRENCY,
      unitCode: "MON",
    },
  };
}

/** The limit lines for one plan card, e.g. "5 clients", "30 campaigns per month". */
export function planLimitLines(plan: Plan): string[] {
  const { clients, campaignsPerMonth, roadmapsPerMonth, imagesPerMonth } = plan.limits;
  return [
    plural(clients, "client", "clients"),
    limitLine(campaignsPerMonth, "campaign", "campaigns", "per month"),
    limitLine(roadmapsPerMonth, "weekly roadmap", "weekly roadmaps", "per month"),
    `${plural(imagesPerMonth, "image generation", "image generations")} per month`,
  ];
}

/** What a plan card adds on top of the plan below it. */
export function planInheritsLine(plan: Plan): string | null {
  const index = PLANS.findIndex((p) => p.id === plan.id);
  return index > 0 ? `Everything in ${PLANS[index - 1].name}` : null;
}

function cell(value: PlanLimit): string {
  return value === "unlimited" ? "Unlimited" : String(value);
}

/** A comparison cell: a value, or `true` for a feature the plan includes. Every plan includes every shared feature. */
export type ComparisonValue = true | string;

export interface ComparisonRow {
  label: string;
  values: Record<PlanId, ComparisonValue>;
}

function byPlan(pick: (plan: Plan) => ComparisonValue): Record<PlanId, ComparisonValue> {
  return Object.fromEntries(PLANS.map((p) => [p.id, pick(p)])) as Record<PlanId, ComparisonValue>;
}

/** Rows of the "Compare plans" table on `/pricing`. */
export const COMPARISON_ROWS: readonly ComparisonRow[] = [
  { label: "Clients", values: byPlan((p) => String(p.limits.clients)) },
  { label: "Campaigns per month", values: byPlan((p) => cell(p.limits.campaignsPerMonth)) },
  { label: "Weekly roadmaps per month", values: byPlan((p) => cell(p.limits.roadmapsPerMonth)) },
  { label: "Image generations per month", values: byPlan((p) => String(p.limits.imagesPerMonth)) },
  ...SHARED_FEATURES.map((label) => ({ label, values: byPlan(() => true) })),
];
