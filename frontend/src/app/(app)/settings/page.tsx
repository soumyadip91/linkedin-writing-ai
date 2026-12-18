"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { api, unwrap, type Schemas } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import {
  DeleteAccountSection,
  ExportSection,
  UsageSection,
  WritingDefaultsSection,
} from "@/components/account/settings-sections";
import { meQueryKey, useMe } from "@/lib/auth";
import { changePasswordSchema, PASSWORD_MIN, profileSchema } from "@/lib/validation";

export default function SettingsPage() {
  const me = useMe();
  return (
    <div className="grid gap-6">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <ProfileSection />
      <WritingDefaultsSection />
      <UsageSection />
      <PasswordSection />
      <SessionsSection />
      <ExportSection emailVerified={me.data?.email_verified ?? false} />
      <DeleteAccountSection />
    </div>
  );
}

type ProfileValues = z.infer<typeof profileSchema>;

function ProfileSection() {
  const profile = useQuery({ queryKey: ["profile"], queryFn: () => unwrap(api.GET("/api/v1/account/profile")) });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Profile</CardTitle>
        <CardDescription>Used to tailor suggestions to you. Your headline and industry are optional.</CardDescription>
      </CardHeader>
      <CardContent>
        {profile.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
        {profile.isError ? <Alert tone="error">{errorMessage(profile.error)}</Alert> : null}
        {profile.data ? <ProfileForm initial={profile.data} /> : null}
      </CardContent>
    </Card>
  );
}

function ProfileForm({ initial }: { initial: Schemas["ProfileOut"] }) {
  const queryClient = useQueryClient();
  const [saved, setSaved] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting, isDirty },
    reset,
  } = useForm<ProfileValues>({
    resolver: zodResolver(profileSchema),
    defaultValues: {
      display_name: initial.display_name,
      headline: initial.headline ?? "",
      industry: initial.industry ?? "",
      timezone: initial.timezone,
      ai_training_opt_in: initial.ai_training_opt_in,
    },
  });

  const onSubmit = handleSubmit(async (values) => {
    setSaved(false);
    setServerError(null);
    try {
      const updated = await unwrap(
        api.PUT("/api/v1/account/profile", {
          body: { ...values, headline: values.headline || null, industry: values.industry || null },
        }),
      );
      queryClient.setQueryData(["profile"], updated);
      await queryClient.invalidateQueries({ queryKey: meQueryKey });
      reset(values);
      setSaved(true);
    } catch (error) {
      setServerError(errorMessage(error));
    }
  });

  return (
    <form onSubmit={onSubmit} noValidate className="grid gap-4 sm:grid-cols-2">
      {serverError ? <Alert tone="error" className="sm:col-span-2">{serverError}</Alert> : null}
      {saved ? <Alert tone="success" className="sm:col-span-2">Profile saved.</Alert> : null}
      <FormField id="display_name" label="Name" error={errors.display_name?.message}>
        <Input id="display_name" aria-invalid={!!errors.display_name} {...register("display_name")} />
      </FormField>
      <FormField id="timezone" label="Time zone" hint="IANA name, for example Europe/London" error={errors.timezone?.message}>
        <Input id="timezone" aria-invalid={!!errors.timezone} {...register("timezone")} />
      </FormField>
      <FormField id="headline" label="Headline" error={errors.headline?.message}>
        <Input id="headline" aria-invalid={!!errors.headline} {...register("headline")} />
      </FormField>
      <FormField id="industry" label="Industry" error={errors.industry?.message}>
        <Input id="industry" aria-invalid={!!errors.industry} {...register("industry")} />
      </FormField>
      <label className="flex items-start gap-3 text-sm sm:col-span-2">
        <input type="checkbox" className="mt-1" {...register("ai_training_opt_in")} />
        <span>
          Allow my content to be used to improve the product.{" "}
          <span className="text-muted-foreground">Off by default. You can change this at any time.</span>
        </span>
      </label>
      <div className="sm:col-span-2">
        <Button type="submit" disabled={isSubmitting || !isDirty}>
          {isSubmitting ? "Saving…" : "Save profile"}
        </Button>
      </div>
    </form>
  );
}

type PasswordValues = z.infer<typeof changePasswordSchema>;

function PasswordSection() {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<PasswordValues>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { current_password: "", new_password: "", confirm: "" },
  });

  const onSubmit = handleSubmit(async ({ current_password, new_password }) => {
    setMessage(null);
    setServerError(null);
    try {
      const result = await unwrap(api.PUT("/api/v1/account/password", { body: { current_password, new_password } }));
      reset();
      setMessage(result.message);
      await queryClient.invalidateQueries({ queryKey: ["sessions"] });
    } catch (error) {
      setServerError(errorMessage(error));
    }
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Password</CardTitle>
        <CardDescription>Changing your password signs you out everywhere else.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={onSubmit} noValidate className="grid max-w-md gap-4">
          {serverError ? <Alert tone="error">{serverError}</Alert> : null}
          {message ? <Alert tone="success">{message}</Alert> : null}
          <FormField id="current_password" label="Current password" error={errors.current_password?.message}>
            <Input
              id="current_password"
              type="password"
              autoComplete="current-password"
              aria-invalid={!!errors.current_password}
              {...register("current_password")}
            />
          </FormField>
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
          <div>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Changing…" : "Change password"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function SessionsSection() {
  const queryClient = useQueryClient();
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: () => unwrap(api.GET("/api/v1/account/sessions")) });
  const revoke = useMutation({
    mutationFn: async (id: string) => {
      const { response } = await api.DELETE("/api/v1/account/sessions/{session_id}", {
        params: { path: { session_id: id } },
      });
      if (!response.ok) throw new Error("Could not sign out that session.");
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["sessions"] }),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Where you are signed in</CardTitle>
        <CardDescription>Sign out any session you do not recognise.</CardDescription>
      </CardHeader>
      <CardContent>
        {sessions.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
        {sessions.isError ? <Alert tone="error">{errorMessage(sessions.error)}</Alert> : null}
        {revoke.isError ? <Alert tone="error">{errorMessage(revoke.error)}</Alert> : null}
        <ul className="divide-y divide-border text-sm">
          {sessions.data?.map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-4 py-3">
              <div className="min-w-0">
                <p className="truncate font-medium">{s.user_agent || "Unknown device"}</p>
                <p className="text-muted-foreground">
                  {s.ip ?? "Unknown address"} · signed in {new Date(s.created_at).toLocaleString()}
                </p>
              </div>
              {s.current ? (
                <span className="text-xs font-medium text-primary">This device</span>
              ) : (
                <Button variant="outline" size="sm" onClick={() => revoke.mutate(s.id)} disabled={revoke.isPending}>
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
