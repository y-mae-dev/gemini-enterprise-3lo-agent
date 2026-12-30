import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export default function Consented() {
  return (
    <main className="mx-auto max-w-xl px-4 py-16">
      <Card>
        <CardHeader>
          <CardTitle>同意が済みました</CardTitle>
          <CardDescription>このタブを閉じて、元の画面で「続ける」を押してください。</CardDescription>
        </CardHeader>
      </Card>
    </main>
  );
}
