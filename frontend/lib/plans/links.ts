/**
 * Where every signed-in upgrade link points. The Account page renders an
 * element with this id for every subscription status: the plan picker for
 * trialing, expired and cancelled accounts, otherwise the "Change plan" block.
 */
export const CHOOSE_PLAN_ID = "choose-plan";
export const CHOOSE_PLAN_HREF = `/account#${CHOOSE_PLAN_ID}`;
