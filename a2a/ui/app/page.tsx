"use client";

import { useEffect, useState } from "react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

type Reply = {
  answer?: string;
  agent_user_id?: string | null;
  bigquery_user?: string | null;
  context_id?: string | null;
  consent_url?: string;
  error?: string;
};

async function post(path: string, body: object = {}): Promise<Reply> {
  try {
    const r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const j = await r.json();
    if (r.ok) return j;
    return { error: j.error ?? (typeof j.detail === "string" ? j.detail : "入力を確かめてください") };
  } catch {
    return { error: "応答を受け取れませんでした" };
  }
}

function Account({ label, value, me }: { label: string; value?: string | null; me: string }) {
  return (
    <Card size="sm">
      <CardHeader>
        <CardDescription>{label}</CardDescription>
        <CardTitle className="break-all">{value ?? "応答に含まれていません"}</CardTitle>
      </CardHeader>
      {value && (
        <CardContent>
          <Badge variant={value === me ? "secondary" : "destructive"}>
            {value === me ? "ログイン中のアカウントと同じ" : "ログイン中のアカウントと違う"}
          </Badge>
        </CardContent>
      )}
    </Card>
  );
}

export default function Page() {
  const [me, setMe] = useState<string | null>();
  const [text, setText] = useState("BigQuery で誰として動いている？ lab_a_only の sample も読んで");
  const [contextId, setContextId] = useState("");
  const [reply, setReply] = useState<Reply>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch("/me")
      .then(async (r) => setMe(r.ok ? (await r.json()).email : null))
      .catch(() => setMe(null));
  }, []);

  async function send(path: string, body?: object) {
    setBusy(true);
    setReply(undefined);
    setReply(await post(path, body));
    setBusy(false);
  }

  if (me === undefined) return null;
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-12">
      <header className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold">A2A エージェントに質問する</h1>
        {me && (
          <div className="flex items-center gap-3 text-sm">
            <span>ログイン中: <b id="me">{me}</b></span>
            <Button variant="outline" size="sm" onClick={() => post("/logout").then(() => location.reload())}>
              ログアウト
            </Button>
          </div>
        )}
      </header>

      {!me ? (
        <Card>
          <CardHeader>
            <CardTitle>ログインしてください</CardTitle>
            <CardDescription>ログインしたアカウントとして、エージェントに質問します。</CardDescription>
          </CardHeader>
          <CardContent>
            <a href="/login" className={buttonVariants()}>Google でログイン</a>
          </CardContent>
        </Card>
      ) : (
        <>
          <Card>
            <CardContent>
              <form
                className="flex flex-col gap-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  send("/ask", { text, context_id: contextId });
                }}
              >
                <div className="flex flex-col gap-2">
                  <Label htmlFor="q">質問</Label>
                  <Input id="q" value={text} maxLength={2000} required onChange={(e) => setText(e.target.value)} />
                </div>
                <div className="flex flex-col gap-2">
                  <Label htmlFor="c">会話の ID（空欄なら前の質問の続き）</Label>
                  <Input id="c" value={contextId} maxLength={64} pattern="[0-9A-Za-z\-]*" className="font-mono"
                    onChange={(e) => setContextId(e.target.value.trim())} />
                </div>
                <Button type="submit" disabled={busy} className="self-start">
                  {busy ? "回答を待っています…" : "送信"}
                </Button>
              </form>
            </CardContent>
          </Card>

          <section id="result" aria-live="polite" className="flex flex-col gap-4">
            {reply?.error && (
              <Alert variant="destructive">
                <AlertTitle>回答を取得できませんでした</AlertTitle>
                <AlertDescription>{reply.error}</AlertDescription>
              </Alert>
            )}
            {reply?.consent_url && (
              <Alert>
                <AlertTitle>BigQuery を読むための同意が必要です</AlertTitle>
                <AlertDescription className="flex flex-col gap-3">
                  <p>同意画面で許可したあと、この画面に戻って「続ける」を押してください。</p>
                  <div className="flex gap-2">
                    <a id="consent" href={reply.consent_url} target="_blank" rel="noopener noreferrer"
                      className={buttonVariants()}>同意画面を開く</a>
                    <Button id="resume" variant="outline" disabled={busy} onClick={() => send("/resume")}>続ける</Button>
                  </div>
                </AlertDescription>
              </Alert>
            )}
            {reply?.answer !== undefined && (
              <>
                <Card>
                  <CardHeader>
                    <CardTitle>回答</CardTitle>
                  </CardHeader>
                  <CardContent className="whitespace-pre-wrap break-words">{reply.answer}</CardContent>
                </Card>
                <div className="grid gap-4 sm:grid-cols-2">
                  <Account label="エージェントが使ったユーザー ID" value={reply.agent_user_id} me={me} />
                  <Account label="BigQuery を読んだアカウント" value={reply.bigquery_user} me={me} />
                </div>
              </>
            )}
            {reply?.context_id && (
              <p className="text-sm text-muted-foreground">会話の ID: <span id="ctx" className="font-mono">{reply.context_id}</span></p>
            )}
          </section>
        </>
      )}
    </main>
  );
}
