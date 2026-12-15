"use client";

import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef } from "react";

import { Alert } from "@/components/ui/alert";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";

function VerifyContent() {
  const token = useSearchParams().get("token");
  const started = useRef(false);
  const verify = useMutation({
    mutationFn: (value: string) => unwrap(api.POST("/api/v1/auth/verify-email", { body: { token: value } })),
  });
  const { mutate } = verify;

  useEffect(() => {
    // Tokens are single-use: guard against React strict-mode double effects.
    if (token && !started.current) {
      started.current = true;
      mutate(token);
    }
  }, [token, mutate]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Confirm your email</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4">
        {!token ? <Alert tone="error">This link is incomplete. Open the link from your email again.</Alert> : null}
        {verify.isPending ? <p className="text-sm text-muted-foreground">Confirming…</p> : null}
        {verify.isSuccess ? <Alert tone="success">{verify.data.message}</Alert> : null}
        {verify.isError ? <Alert tone="error">{errorMessage(verify.error)}</Alert> : null}
        <Link className="text-sm text-primary hover:underline" href="/dashboard">
          Continue
        </Link>
      </CardContent>
    </Card>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense>
      <VerifyContent />
    </Suspense>
  );
}
