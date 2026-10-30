/**
 * Delivers sign-in codes. In production through Resend (resend.com), from an
 * address on a domain verified there. On a local `wrangler dev` run, with
 * SIGN_IN_CODE_DELIVERY=log in .dev.vars, the code is printed to the
 * wrangler console instead, so no email account is needed to try sign-in.
 */

import type { Env } from "./environment.ts";

export class SignInEmailNotConfiguredError extends Error {}

export async function deliverSignInCode(env: Env, email: string, code: string): Promise<void> {
  if (env.SIGN_IN_CODE_DELIVERY === "log") {
    console.log(`[sign-in] code for ${email}: ${code}`);
    return;
  }
  if (!env.RESEND_API_KEY || !env.SIGN_IN_EMAIL_FROM) {
    throw new SignInEmailNotConfiguredError("Set RESEND_API_KEY and SIGN_IN_EMAIL_FROM to email sign-in codes.");
  }

  const response = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { authorization: `Bearer ${env.RESEND_API_KEY}`, "content-type": "application/json" },
    body: JSON.stringify({
      from: env.SIGN_IN_EMAIL_FROM,
      to: [email],
      subject: `${code} is your Spooky sign-in code`,
      text: `Your Spooky sign-in code is ${code}.\n\nType it into the Spooky panel. It works for 10 minutes.\n\nIf you didn't ask for this, you can ignore this email.`,
      html: `<p>Your Spooky sign-in code is</p><p style="font-size:28px;font-weight:600;letter-spacing:4px">${code}</p><p>Type it into the Spooky panel. It works for 10 minutes.</p><p style="color:#71717A">If you didn't ask for this, you can ignore this email.</p>`,
    }),
  });
  if (!response.ok) {
    throw new Error(`Resend error ${response.status}: ${await response.text()}`);
  }
}
