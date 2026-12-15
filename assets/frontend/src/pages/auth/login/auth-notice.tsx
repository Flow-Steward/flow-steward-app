import { AlertCircle, AlertTriangle, Info } from "lucide-react";
import { motion } from "motion/react";

import type { AuthNotice } from "@/pages/auth/login/login-errors";
import { AUTH_NOTICE_MOTION } from "@/pages/auth/public-auth-motion-config";

export function Notice({ notice, role = "alert" }: Readonly<{ notice: AuthNotice; role?: "alert" | "status" }>) {
  let Icon = Info;
  if (notice.tone === "danger") {
    Icon = AlertCircle;
  } else if (notice.tone === "warning") {
    Icon = AlertTriangle;
  }

  return (
    <motion.div
      {...AUTH_NOTICE_MOTION}
      className="fs-public-auth__alert"
      data-tone={notice.tone}
      role={role}
    >
      <span aria-hidden="true" className="fs-public-auth__alert-icon">
        <Icon data-icon size={16} strokeWidth={2} />
      </span>
      <div>
        <strong>{notice.title}</strong>
        <p>{notice.copy}</p>
      </div>
    </motion.div>
  );
}
