import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { Button, Card, Field, InlineError, Input } from "../components/ui";

export function LoginPage() {
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<"login" | "register">("login");
  const login = useMutation({
    mutationFn: async () => {
      if (mode === "register") await api.post("/auth/register", { email, password });
      return api.post("/auth/login", { email, password });
    },
    onSuccess: () => qc.invalidateQueries(),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    login.mutate();
  };
  return (
    <div className="flex min-h-full items-center justify-center p-4">
      <Card className="w-full max-w-sm">
        <div className="mb-4 flex items-center gap-2">
          <img src="/radar.svg" alt="" className="h-6 w-6" />
          <h1 className="font-semibold">JobRadar AI</h1>
        </div>
        <form onSubmit={submit} className="space-y-3">
          <Field label="Email">
            <Input type="email" required autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Field label="Password" hint={mode === "register" ? "At least 8 characters." : undefined}>
            <Input
              type="password"
              required
              minLength={8}
              autoComplete={mode === "register" ? "new-password" : "current-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          <InlineError error={login.error} />
          <Button type="submit" variant="primary" className="w-full" busy={login.isPending}>
            {mode === "login" ? "Sign in" : "Create administrator account"}
          </Button>
        </form>
        <button
          type="button"
          className="mt-3 text-xs text-slate-500 hover:underline"
          onClick={() => setMode(mode === "login" ? "register" : "login")}
        >
          {mode === "login" ? "First time? Create the administrator account" : "Back to sign in"}
        </button>
      </Card>
    </div>
  );
}
