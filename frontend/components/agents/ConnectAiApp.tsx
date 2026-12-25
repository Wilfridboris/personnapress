"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { ACCESS_INSTRUCTIONS, NO_TOKEN_LINE, SIGN_IN_PENDING_LINE, TOKEN_SAFETY_LINE } from "@/lib/aiAgents";
import {
  READY_APPS,
  TOKEN_PLACEHOLDER,
  appSteps,
  findReadyApp,
  type AiAppId,
  type TokenAiApp,
} from "@/lib/aiApps";

export const CREATE_TOKEN_BUTTON_ID = "create-access-token";

interface ConnectAiAppProps {
  /** The app `?app=` names, already checked. */
  initialApp: AiAppId | null;
  onCreateToken: (app: TokenAiApp) => void;
  createDisabledReason?: string;
}

/** Starts from the app the person uses, then shows only that app's steps. */
export function ConnectAiApp({ initialApp, onCreateToken, createDisabledReason }: ConnectAiAppProps) {
  const [appId, setAppId] = useState<AiAppId | null>(initialApp);
  const app = findReadyApp(appId);

  return (
    <>
      <ChoiceGroup<AiAppId>
        layout="segmented"
        label="Which AI app do you use?"
        instructions={ACCESS_INSTRUCTIONS}
        options={READY_APPS.map(({ id, label }) => ({ value: id, label }))}
        value={appId}
        onChange={setAppId}
        className="max-w-prose"
      />
      {SIGN_IN_PENDING_LINE && (
        <p className="mt-3 max-w-prose font-body text-sm text-graphite text-pretty">{SIGN_IN_PENDING_LINE}</p>
      )}
      <p role="status" className="sr-only">
        {app ? `Steps for ${app.label}` : ""}
      </p>
      {app && (
        <>
          <ol
            aria-label={`Steps for ${app.label}`}
            className="mt-8 max-w-prose list-decimal space-y-6 pl-5 font-body text-sm text-ink marker:font-semibold"
          >
            {appSteps(app)?.map((step) => (
              <li key={`${app.id}-${step.text}`} className="pl-1">
                <p className="text-pretty">{step.text}</p>
                {step.snippets?.map((snippet) => (
                  <CodeBlock
                    key={snippet.label}
                    label={snippet.label}
                    hint={snippet.hint}
                    value={snippet.build(TOKEN_PLACEHOLDER)}
                    className="mt-3"
                  />
                ))}
                {step.createToken && app.method === "token" && (
                  <div className="mt-3">
                    <Button
                      id={CREATE_TOKEN_BUTTON_ID}
                      onClick={() => onCreateToken(app)}
                      disabledReason={createDisabledReason}
                      className="max-md:w-full"
                    >
                      Create access token
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ol>
          <p className="mt-6 max-w-prose font-body text-sm text-ink text-pretty">{app.method === "token" ? TOKEN_SAFETY_LINE : NO_TOKEN_LINE}</p>
        </>
      )}
    </>
  );
}
