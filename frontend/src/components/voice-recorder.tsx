import { useQuery } from "@tanstack/react-query";
import { Mic, Square, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, getCsrfToken, refreshSession, unwrap, type Problem, type Schemas } from "@/api/client";
import { transcriptionConfigQuery } from "@/api/queries";
import { Button } from "@/components/ui/button";

interface BrowserSpeechResult {
  transcript: string;
}

interface BrowserSpeechEvent {
  results: ArrayLike<ArrayLike<BrowserSpeechResult>>;
}

interface BrowserSpeechRecognition {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((e: BrowserSpeechEvent) => void) | null;
  onerror: ((e: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
}

type SpeechCtor = new () => BrowserSpeechRecognition;

function speechRecognitionCtor(): SpeechCtor | undefined {
  const w = window as unknown as { SpeechRecognition?: SpeechCtor; webkitSpeechRecognition?: SpeechCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition;
}

async function uploadAudioForTranscription(file: Blob, filename: string): Promise<Schemas["TranscriptionJobOut"]> {
  const attempt = async () => {
    const form = new FormData();
    form.append("file", file, filename);
    form.append("language", "en");
    const res = await fetch("/api/v1/transcription/upload", {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRF-Token": getCsrfToken() },
      body: form,
    });
    const body = (await res.json().catch(() => undefined)) as unknown;
    if (!res.ok) throw new ApiError(res.status, body as Problem | undefined);
    return body as Schemas["TranscriptionJobOut"];
  };

  try {
    return await attempt();
  } catch (e) {
    if (e instanceof ApiError && e.status === 401 && (await refreshSession())) {
      return attempt();
    }
    throw e;
  }
}

export function VoiceRecorder({
  disabled,
  onTranscript,
}: {
  disabled?: boolean;
  onTranscript: (text: string) => void;
}) {
  const config = useQuery(transcriptionConfigQuery);
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [statusNote, setStatusNote] = useState<string>();
  const [error, setError] = useState<string>();
  const recognitionRef = useRef<BrowserSpeechRecognition | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        recorderRef.current.stop();
      }
    };
  }, []);

  const provider = config.data?.provider ?? "browser";
  const serverMode = config.data?.server_upload_enabled ?? false;
  const hasBrowserSpeech = typeof window !== "undefined" && !!speechRecognitionCtor();

  const pollAndEmit = async (jobId: string) => {
    setStatusNote("Transcribing audio…");
    for (let i = 0; i < 60; i++) {
      const job = await unwrap(api.GET("/api/v1/transcription/{job_id}", { params: { path: { job_id: jobId } } }));
      if (job.status === "ready") {
        if (job.transcript) onTranscript(job.transcript);
        setStatusNote(undefined);
        return;
      }
      if (job.status === "failed") {
        throw new Error(job.error || "Transcription failed.");
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    throw new Error("Transcription timed out.");
  };

  const handleServerBlob = async (blob: Blob, filename: string) => {
    setBusy(true);
    setError(undefined);
    try {
      setStatusNote("Uploading audio…");
      const job = await uploadAudioForTranscription(blob, filename);
      await pollAndEmit(job.job_id);
    } catch (e) {
      setStatusNote(undefined);
      setError(e instanceof Error ? e.message : "Could not transcribe audio.");
    } finally {
      setBusy(false);
    }
  };

  const startBrowserDictation = () => {
    const Ctor = speechRecognitionCtor();
    if (!Ctor) {
      setError("Your browser does not support built-in speech recognition.");
      return;
    }
    setError(undefined);
    const rec = new Ctor();
    rec.lang = "en-US";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    rec.onresult = (e) => {
      const chunks: string[] = [];
      for (let i = 0; i < e.results.length; i++) {
        const alt = e.results[i]?.[0];
        if (alt?.transcript) chunks.push(alt.transcript.trim());
      }
      const joined = chunks.join(" ").trim();
      if (joined) onTranscript(joined);
    };
    rec.onerror = (e) => {
      setError(e.error ? `Speech recognition error: ${e.error}` : "Speech recognition failed.");
      setListening(false);
    };
    rec.onend = () => {
      setListening(false);
      setStatusNote(undefined);
    };
    recognitionRef.current = rec;
    setListening(true);
    setStatusNote("Listening…");
    rec.start();
  };

  const startServerRecording = async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("Microphone recording is unavailable in this browser. Upload an audio file instead.");
      return;
    }
    setError(undefined);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" });
        void handleServerBlob(blob, "dictation.webm");
      };
      recorderRef.current = recorder;
      setListening(true);
      setStatusNote("Recording…");
      recorder.start();
    } catch {
      setError("Microphone access was denied.");
    }
  };

  const stop = () => {
    if (serverMode) {
      recorderRef.current?.stop();
    } else {
      recognitionRef.current?.stop();
    }
    setListening(false);
  };

  return (
    <div className="grid gap-2 rounded-md border border-line bg-surface-2/50 p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {!listening ? (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={disabled || busy || (!serverMode && !hasBrowserSpeech)}
              onClick={() => (serverMode ? void startServerRecording() : startBrowserDictation())}
            >
              <Mic aria-hidden /> Dictate ({provider})
            </Button>
          ) : (
            <Button type="button" size="sm" variant="danger" onClick={stop}>
              <Square aria-hidden /> Stop dictation
            </Button>
          )}
          {serverMode && (
            <label className="inline-flex">
              <span className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 text-xs font-medium shadow-card has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring">
                <Upload className="size-3.5" aria-hidden /> Upload audio
                <input
                  type="file"
                  accept="audio/*"
                  className="sr-only"
                  disabled={disabled || busy}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleServerBlob(f, f.name);
                    e.target.value = "";
                  }}
                />
              </span>
            </label>
          )}
          {statusNote && (
            <span role="status" className="text-xs text-muted">
              {statusNote}
            </span>
          )}
        </div>
      </div>
      <p className="text-xs text-muted">
        {config.data?.privacy_note ?? "Browser speech recognition: audio stays off SMMS servers."}
      </p>
      {!serverMode && !hasBrowserSpeech && (
        <p className="text-xs text-warning">
          Speech recognition is not supported in this browser.
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
