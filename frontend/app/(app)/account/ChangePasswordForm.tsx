"use client";

import { useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Input } from "@/components/ui/Input";
import { accountApi, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";

export const PASSWORD_MIN_LENGTH = 8;
export const PASSWORD_MAX_LENGTH = 128;
export const NEW_PASSWORD_HINT = "At least 8 characters.";
export const PASSWORD_CHANGED_MESSAGE = "Password changed.";
export const CURRENT_REQUIRED_MESSAGE = "Enter your current password.";
export const CONFIRM_MISMATCH_MESSAGE = "The passwords do not match.";
export const PASSWORD_RATE_LIMITED_MESSAGE = "Too many attempts. Wait a minute and try again.";
export const PASSWORD_FAILED_MESSAGE = "The password was not changed. Try again.";
/** bcrypt reads at most 72 bytes; the server refuses more (422). */
export const PASSWORD_MAX_BYTES = 72;
export const PASSWORD_TOO_LONG_MESSAGE = "Use at most 72 bytes.";

const encoder = new TextEncoder();

/** UTF-8 byte length: "é" is 2 bytes, so 37 of them are over the limit. */
export function passwordBytes(value: string): number {
  return encoder.encode(value).length;
}

interface FieldErrors {
  current?: string;
  next?: string;
  confirm?: string;
}

function validate(current: string, next: string, confirm: string): FieldErrors {
  const errors: FieldErrors = {};
  if (!current) errors.current = CURRENT_REQUIRED_MESSAGE;
  if (next.length < PASSWORD_MIN_LENGTH) errors.next = NEW_PASSWORD_HINT;
  else if (passwordBytes(next) > PASSWORD_MAX_BYTES) errors.next = PASSWORD_TOO_LONG_MESSAGE;
  if (!errors.next && confirm !== next) errors.confirm = CONFIRM_MISMATCH_MESSAGE;
  return errors;
}

/** Profile: change the password of an account that has one (s36). */
export function ChangePasswordForm() {
  const addToast = useUIStore((s) => s.addToast);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const inFlight = useRef(false);
  const currentRef = useRef<HTMLInputElement>(null);
  const nextRef = useRef<HTMLInputElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);

  function focusFirstInvalid(found: FieldErrors) {
    if (found.current) currentRef.current?.focus();
    else if (found.next) nextRef.current?.focus();
    else if (found.confirm) confirmRef.current?.focus();
  }

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (inFlight.current) return;
    const found = validate(current, next, confirm);
    setErrors(found);
    setFormError(null);
    if (Object.keys(found).length > 0) {
      focusFirstInvalid(found);
      return;
    }
    inFlight.current = true;
    setSaving(true);
    try {
      await accountApi.changePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirm("");
      setErrors({});
      addToast(PASSWORD_CHANGED_MESSAGE, "success");
    } catch (err) {
      if (err instanceof APIError && err.code === "CURRENT_PASSWORD_INCORRECT") {
        const fieldErrors = { current: err.message };
        setErrors(fieldErrors);
        focusFirstInvalid(fieldErrors);
      } else if (err instanceof APIError && err.code === "PASSWORD_UNCHANGED") {
        const fieldErrors = { next: err.message };
        setErrors(fieldErrors);
        focusFirstInvalid(fieldErrors);
      } else if (err instanceof APIError && err.status === 422) {
        // Body validation: the only limit the form cannot be sure of is the byte limit.
        const fieldErrors = { next: PASSWORD_TOO_LONG_MESSAGE };
        setErrors(fieldErrors);
        focusFirstInvalid(fieldErrors);
      } else if (err instanceof APIError && err.status === 429) {
        setFormError(PASSWORD_RATE_LIMITED_MESSAGE);
      } else if (err instanceof APIError && err.message && err.status >= 400 && err.status < 500) {
        // PASSWORD_NOT_SET and other refusals carry a plain message.
        setFormError(err.message);
      } else {
        setFormError(PASSWORD_FAILED_MESSAGE);
      }
    } finally {
      setSaving(false);
      inFlight.current = false;
    }
  }

  return (
    <form noValidate onSubmit={handleSubmit} aria-labelledby="change-password-heading" className="max-w-md space-y-5">
      <h3 id="change-password-heading" className="font-body text-base font-semibold text-ink">
        Change password
      </h3>
      {formError && <InlineAlert tone="danger">{formError}</InlineAlert>}
      <Field id="current-password" label="Current password" error={errors.current}>
        <Input
          ref={currentRef}
          type="password"
          autoComplete="current-password"
          value={current}
          maxLength={PASSWORD_MAX_LENGTH}
          onChange={(e) => setCurrent(e.target.value)}
          disabled={saving}
        />
      </Field>
      <Field id="new-password" label="New password" hint={NEW_PASSWORD_HINT} error={errors.next}>
        <Input
          ref={nextRef}
          type="password"
          autoComplete="new-password"
          value={next}
          maxLength={PASSWORD_MAX_LENGTH}
          onChange={(e) => setNext(e.target.value)}
          disabled={saving}
        />
      </Field>
      <Field id="confirm-password" label="Confirm new password" error={errors.confirm}>
        <Input
          ref={confirmRef}
          type="password"
          autoComplete="new-password"
          value={confirm}
          maxLength={PASSWORD_MAX_LENGTH}
          onChange={(e) => setConfirm(e.target.value)}
          disabled={saving}
        />
      </Field>
      <Button type="submit" variant="secondary" loading={saving} loadingLabel="Changing password">
        Change password
      </Button>
    </form>
  );
}
