// Typed client for the FastAPI backend (api/main.py). Every call returns parsed JSON or throws ApiError
// with a readable Arabic/English message taken from FastAPI's "detail" field.

export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export type AuthUser = {
  user_id: number; username: string; role: "student" | "admin"; student_id: number | null;
  student_number: string | null; full_name: string | null; status: string | null; program: string | null;
};

export type Meeting = { day: string; start: string; end: string; meeting_type?: string };

export type Profile = {
  student_number: string; name: string; status: string; program: { code: string; name: string } | string;
  level_name: string; cumulative_gpa: number | null; last_main_term_gpa: number | null; academic_warning: boolean;
  earned_hours: number; in_progress_hours: number; total_hours_required: number; remaining_hours: number;
  remaining_hours_after_current_term: number; current_term: string; next_term: string; next_term_label: string;
  next_term_credit_limit?: { min_hours: number; max_hours: number; max_courses?: number };
  email: string | null; telegram_linked: boolean; telegram_username: string | null;
  registration_terms: { code: string; label: string }[];
};

export type Section = {
  section_id: number; section_code: string; capacity: number; enrolled_count: number; seats_available: number;
  status: string; instructor?: string | null; meeting_times: Meeting[];
};

export type OptionCourse = {
  code: string; name: string; credit_hours: number; course_type: string; conditional: boolean; is_retake?: boolean;
  requirement_groups: string[]; sections: Section[]; must_take_together_with?: string[];
  only_if_passing_current_courses?: string[]; note?: string;
};

export type RegisteredCourse = {
  code: string; name: string; credit_hours: number; section_id: number; section_code: string;
  meeting_times: Meeting[]; conditional: boolean;
};
export type Registration = { term: string; status: string; revision: number; courses: RegisteredCourse[]; total_hours: number };

export type CreditLimit = {
  min_hours: number; max_hours: number; max_courses?: number | null; min_program_courses?: number | null;
  max_university_courses?: number | null; gpa_basis?: string;
};

export type RegistrationOptions = {
  term: string; term_label: string; credit_limit: CreditLimit; courses: OptionCourse[];
  blocked: { code: string; name: string; blocked_because?: string[] }[]; notes: string[];
  current_registration: Registration | null;
};

export type ValidationIssue = { code: string; message: string; course?: string };
export type Validation = {
  valid: boolean; errors: ValidationIssue[]; warnings: string[]; total_hours: number; course_count: number;
  courses: RegisteredCourse[];
};

export type ChatResult = { answer: string; thread_id: string; intent: string | null; trace: string[]; awaiting_confirmation: boolean };

export type ExceptionRequest = {
  request_no: string; title: string; status: string; term: string; course_codes: string[]; bylaw_ref: string;
  approver: string | null; justification: string; params: Record<string, unknown>; submitted_at: string | null;
  decided_by: string | null; decided_at: string | null; decision_note: string | null;
};

export type PendingRequest = ExceptionRequest & { student_number: string; full_name: string; approver_role: string };

export type SeatAlert = {
  id: number; course_code: string; course_name?: string; term: string; channel: "TELEGRAM" | "EMAIL" | "BOTH";
  status: "ACTIVE" | "CANCELLED" | "EXPIRED"; created_at: string; expires_at?: string | null; notified_at?: string | null;
};

export type NotificationLog = {
  id: number; created_at: string; channel: string; recipient: string | null; subject: string | null; status: "SENT" | "FAILED";
  error: string | null;
};

export type RoadmapTerm = {
  term: string; term_label: string; credit_hours: number; below_minimum_load?: boolean;
  courses: { code: string; name: string; credit_hours: number; critical: boolean }[];
};
export type Roadmap = {
  terms: RoadmapTerm[]; terms_needed: number; graduation_term_label: string | null; complete: boolean;
  critical_courses: string[]; meets_target?: boolean; remaining_hours_after_current_term: number;
};

export type MonitoringStatus = {
  scheduler_healthy: boolean; seconds_since_last_poll: number | null; polls_last_hour: number;
  watches_by_status: Record<string, number>; recent_notifications: (NotificationLog & { student_number: string })[]; hint: string | null;
};

function detailText(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => (typeof item === "string" ? item : (item as { message?: string; msg?: string })?.message
        || (item as { msg?: string })?.msg || JSON.stringify(item))).join("؛ ");
    }
  }
  return fallback;
}

async function request<T>(path: string, init: RequestInit & { token?: string | null } = {}, fallback = "تعذر الاتصال بالخادم"): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (init.token) headers.Authorization = `Bearer ${init.token}`;
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers: { ...headers, ...(init.headers as Record<string, string>) }, cache: "no-store" });
  } catch {
    throw new ApiError(`تعذر الوصول إلى الـ API على ${API_BASE}. تأكد أن FastAPI يعمل وأن API_CORS_ORIGINS يسمح بهذا الموقع.`, 0);
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401) throw new ApiError("انتهت جلسة الدخول، سجّل الدخول مرة أخرى.", 401);
    throw new ApiError(detailText(body, fallback), response.status);
  }
  return body as T;
}

const json = (value: unknown) => JSON.stringify(value);

export const api = {
  health: () => request<{ status: string; llm_available: boolean; llm_provider: string; llm_model: string }>("/health"),
  login: (identifier: string, password: string) =>
    request<{ access_token: string; user: AuthUser }>("/api/v1/auth/login", { method: "POST", body: json({ identifier, password }) }, "بيانات الدخول غير صحيحة"),
  me: (token: string) => request<AuthUser>("/api/v1/me", { token }),
  profile: (token: string) => request<Profile>("/api/v1/students/me", { token }, "تعذر تحميل بيانات الطالب"),
  roadmap: (token: string, target?: number) =>
    request<{ main_plan: Roadmap; alternative_plan: Roadmap }>(`/api/v1/students/me/roadmap${target ? `?target_terms=${target}` : ""}`, { token }),
  chat: (token: string, message: string, threadId: string) =>
    request<ChatResult>("/api/v1/chat", { method: "POST", token, body: json({ message, thread_id: threadId }) }, "تعذر الاتصال بالمرشد"),

  options: (token: string, term: string) => request<RegistrationOptions>(`/api/v1/registration-options/${encodeURIComponent(term)}`, { token }, "تعذر تحميل مقررات التسجيل"),
  validate: (token: string, term: string, sections: Record<string, number>) =>
    request<Validation>(`/api/v1/registrations/${encodeURIComponent(term)}/validate`, { method: "POST", token, body: json({ sections }) }),
  recommend: (token: string, term: string) =>
    request<{ sections: Record<string, number>; excluded_for_timetable: string[]; validation: Validation }>(
      `/api/v1/registrations/${encodeURIComponent(term)}/recommend`, { method: "POST", token }, "تعذر بناء جدول مقترح"),
  repair: (token: string, term: string, sections: Record<string, number>) =>
    request<{ sections: Record<string, number> }>(`/api/v1/registrations/${encodeURIComponent(term)}/repair`, { method: "POST", token, body: json({ sections }) }, "لا توجد تركيبة شعب بدون تعارض"),
  saveRegistration: (token: string, term: string, sections: Record<string, number>, updating: boolean) =>
    request<{ ok: boolean; total_hours: number }>(`/api/v1/registrations/${encodeURIComponent(term)}`, { method: updating ? "PUT" : "POST", token, body: json({ sections }) }, "تعذر حفظ التسجيل"),
  removeRegistration: (token: string, term: string) =>
    request<{ ok: boolean }>(`/api/v1/registrations/${encodeURIComponent(term)}`, { method: "DELETE", token }, "تعذر حذف التسجيل"),

  exceptions: (token: string) => request<{ requests: ExceptionRequest[] }>("/api/v1/exceptions", { token }),
  cancelException: (token: string, no: string) => request(`/api/v1/exceptions/${encodeURIComponent(no)}/cancel`, { method: "POST", token }),

  alerts: (token: string) => request<{ requests: SeatAlert[] }>("/api/v1/seat-alerts", { token }),
  createAlert: (token: string, course_code: string, term: string, channel: SeatAlert["channel"]) =>
    request<SeatAlert & { open_seats_now: number }>("/api/v1/seat-alerts", { method: "POST", token, body: json({ course_code, term, channel }) }, "تعذر إنشاء التنبيه"),
  cancelAlert: (token: string, id: number) => request(`/api/v1/seat-alerts/${id}`, { method: "DELETE", token }),
  notifications: (token: string) => request<{ notifications: NotificationLog[] }>("/api/v1/notifications", { token }),
  telegramLink: (token: string) => request<{ token: string; link_url?: string }>("/api/v1/telegram/link-token", { method: "POST", token }),

  pending: (token: string) => request<{ requests: PendingRequest[] }>("/api/v1/admin/exceptions/pending", { token }),
  decide: (token: string, no: string, decision: "APPROVED" | "REJECTED", note: string) =>
    request(`/api/v1/admin/exceptions/${encodeURIComponent(no)}/decision`, { method: "POST", token, body: json({ decision, note: note || null }) }),
  monitoringStatus: (token: string) => request<MonitoringStatus>("/api/v1/admin/monitoring/status", { token }),
};

export const DAY_AR: Record<string, string> = {
  SATURDAY: "السبت", SUNDAY: "الأحد", MONDAY: "الاثنين", TUESDAY: "الثلاثاء", WEDNESDAY: "الأربعاء", THURSDAY: "الخميس", FRIDAY: "الجمعة",
};
export const DAY_ORDER = ["SATURDAY", "SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"];

export function fmtMeetings(meetings: Meeting[]): string {
  return meetings.map((m) => `${DAY_AR[m.day] || m.day} ${m.start}-${m.end}`).join("، ") || "بدون مواعيد";
}

export function termLabelAr(label: string): string {
  const [season, year] = label.split(" ");
  const map: Record<string, string> = { Fall: "خريف", Spring: "ربيع", Summer: "صيف" };
  return year ? `${map[season] || season} ${year}` : label;
}
