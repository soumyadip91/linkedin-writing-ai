"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { forgotSchema } from "@/lib/validation";

type Values = z.infer<typeof forgotSchema>;

export default function ForgotPasswordPage() {
  const [message, setMessage] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(forgotSchema), defaultValues: { email: "" } });

  const onSubmit = handleSubmit(async (body) => {
    setServerError(null);
    try {
      setMessage((await unwrap(api.POST("/api/v1/auth/password/forgot", { body }))).message);
    } catch (error) {
      setServerError(errorMessage(error));
    }
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Reset your password</CardTitle>
        <CardDescription>We will email you a link that is valid for 30 minutes.</CardDescription>
      </CardHeader>
      <CardContent>
        {message ? (
          <Alert tone="success">{message}</Alert>
        ) : (
          <form onSubmit={onSubmit} noValidate className="grid gap-4">
            {serverError ? <Alert tone="error">{serverError}</Alert> : null}
            <FormField id="email" label="Email" error={errors.email?.message}>
              <Input id="email" type="email" autoComplete="email" aria-invalid={!!errors.email} {...register("email")} />
            </FormField>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Sending…" : "Send reset link"}
            </Button>
          </form>
        )}
        <Link className="mt-4 inline-block text-sm text-primary hover:underline" href="/login">
          Back to sign in
        </Link>
      </CardContent>
    </Card>
  );
}
