import { Link } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { Button, Empty, InlineError } from "./ui";

/** Shown when no candidate profile exists yet. Offers profile creation or synthetic demo data. */
export function NeedCandidate() {
  const qc = useQueryClient();
  const seed = useMutation({
    mutationFn: () => api.post("/demo/seed"),
    onSuccess: () => qc.invalidateQueries(),
  });
  return (
    <Empty title="No profile yet">
      <p>Upload your CV and your profile is filled in for you, or load clearly labelled synthetic demo data to explore.</p>
      <div className="mt-3 flex justify-center gap-2">
        <Link
          to="/candidates"
          className="focus-ring rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-700"
        >
          Upload your CV
        </Link>
        <Button onClick={() => seed.mutate()} busy={seed.isPending}>
          Load synthetic demo
        </Button>
      </div>
      <p className="mt-3 text-xs">
        New here? Read <Link to="/guide" className="text-brand-600 hover:underline">How to use JobRadar</Link>.
      </p>
      <InlineError error={seed.error} />
    </Empty>
  );
}
