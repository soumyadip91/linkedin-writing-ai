"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { PASSWORD_MIN, resetSchema } from "@/lib/validation";

type Values = z.infer<typeof resetSchema>;

function ResetContent() {
  const token = useSearchParams().get("token");
  const router = useRouter();
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(resetSchema), defaultValues: { new_password: "", confirm: "" } });

  const onSubmit = handleSubmit(async ({ new_password }) => {
    if (!token) return;
    setServerError(null);
    try {
      await unwrap(api.POST("/api/v1/auth/password/reset", { body: { token, new_password } }));
      router.replace("/login?notice=reset");
    } catch (error) {
      setServerError(errorMessage(error));
    }
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Choose a new password</CardTitle>
      </CardHeader>
      <CardContent>
        {!token ? (
          <Alert tone="error">This link is incomplete. Request a new reset email.</Alert>
        ) : (
          <form onSubmit={onSubmit} noValidate className="grid gap-4">
            {serverError ? <Alert tone="error">{serverError}</Alert> : null}
            <FormField
              id="new_password"
              label="New password"
              hint={`At least ${PASSWORD_MIN} characters.`}
              error={errors.new_password?.message}
            >
              <Input
                id="new_password"
                type="password"
                autoComplete="new-password"
                aria-invalid={!!errors.new_password}
                {...register("new_password")}
              />
            </FormField>
            <FormField id="confirm" label="Confirm new password" error={errors.confirm?.message}>
              <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} {...register("confirm")} />
            </FormField>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Saving…" : "Reset password"}
            </Button>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense>
      <ResetContent />
    </Suspense>
  );
}
