import { FaqAccordion } from "@/app/_components/FaqAccordion";
import { HOME_FAQ } from "./home.data";
import { SectionHeader } from "./ui";

export function HomeFaq() {
  return (
    <section aria-labelledby="faq-heading" id="faq" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader id="faq-heading" eyebrow="FAQ" title="Questions about AI content creation" />
      <FaqAccordion items={[...HOME_FAQ]} />
    </section>
  );
}
