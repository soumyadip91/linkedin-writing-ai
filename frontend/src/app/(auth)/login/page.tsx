"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { LoginForm } from "@/components/auth/login-form";
import { Alert } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { safeNextPath } from "@/lib/validation";

function LoginContent() {
  const router = useRouter();
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const notice = params.get("notice");

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sign in</CardTitle>
        <CardDescription>Welcome back.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {notice === "reset" ? <Alert tone="success">Your password was reset. Sign in with the new one.</Alert> : null}
        {notice === "expired" ? <Alert>Your session ended. Please sign in again.</Alert> : null}
        {notice === "deleted" ? (
          <Alert tone="success" role="status">
            Your account is being deleted. Your data is removed within 24 hours.
          </Alert>
        ) : null}
        <LoginForm
          onSuccess={() => {
            queryClient.clear();
            router.replace(safeNextPath(params.get("next")));
          }}
        />
        <div className="flex justify-between text-sm">
          <Link className="text-primary hover:underline" href="/forgot-password">
            Forgot your password?
          </Link>
          <Link className="text-primary hover:underline" href="/register">
            Create an account
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginContent />
    </Suspense>
  );
}
