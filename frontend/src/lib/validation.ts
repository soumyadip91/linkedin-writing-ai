import { z } from "zod";

// Mirrors the server's policy for fast feedback. The server remains the authority and may reject
// passwords for reasons not checked here (for example, common passwords).
export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 128;

export const passwordSchema = z
  .string()
  .min(PASSWORD_MIN, `Use at least ${PASSWORD_MIN} characters.`)
  .max(PASSWORD_MAX, `Use at most ${PASSWORD_MAX} characters.`);

export const emailSchema = z.string().trim().min(1, "Enter your email address.").email("Enter a valid email address.");

export const loginSchema = z.object({
  email: emailSchema,
  password: z.string().min(1, "Enter your password."),
});

export const registerSchema = z
  .object({
    display_name: z.string().trim().min(1, "Enter your name.").max(120),
    email: emailSchema,
    password: passwordSchema,
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords do not match." });

export const forgotSchema = z.object({ email: emailSchema });

export const resetSchema = z
  .object({ new_password: passwordSchema, confirm: z.string() })
  .refine((v) => v.new_password === v.confirm, { path: ["confirm"], message: "Passwords do not match." });

export const changePasswordSchema = z
  .object({ current_password: z.string().min(1, "Enter your current password."), new_password: passwordSchema, confirm: z.string() })
  .refine((v) => v.new_password === v.confirm, { path: ["confirm"], message: "Passwords do not match." });

export const profileSchema = z.object({
  display_name: z.string().trim().min(1, "Enter your name.").max(120),
  headline: z.string().trim().max(220),
  industry: z.string().trim().max(120),
  timezone: z.string().trim().min(1).max(64),
  ai_training_opt_in: z.boolean(),
});

/** Only allow same-site relative redirects after sign-in (prevents open redirects). */
export function safeNextPath(next: string | null | undefined, fallback = "/dashboard"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return fallback;
  return next;
}
