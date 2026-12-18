"use client";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { budgetRows, type BudgetReport } from "@/lib/content";

export function BudgetTable({ report }: { report: BudgetReport | null }) {
  const rows = budgetRows(report);
  if (!report || !rows.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Context budget</CardTitle>
        <CardDescription>
          {report.total_tokens.toLocaleString()} of {report.target_tokens.toLocaleString()} target tokens (ceiling{" "}
          {report.ceiling_tokens.toLocaleString()}). Lower-priority material is left out first.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <table className="w-full text-left text-sm">
          <thead className="text-muted-foreground">
            <tr>
              <th className="py-1 font-normal">Slot</th>
              <th className="py-1 font-normal">Used / budget</th>
              <th className="py-1 font-normal">Included</th>
              <th className="py-1 font-normal">Left out</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.slot} className="border-t border-border">
                <td className="py-1">{r.label}</td>
                <td className="py-1">
                  {r.used.toLocaleString()} / {r.budget.toLocaleString()}
                </td>
                <td className="py-1">{r.included}</td>
                <td className="py-1">{r.dropped}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}
