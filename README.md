# KD Continuous Authentication
## Project Documentation

### 1. Project Overview

**Project Title:** Risk-Adaptive Continuous Authentication Using Keystroke Dynamics

KD Continuous Authentication is a behavioural biometric authentication system that continuously verifies whether the person using an authenticated account is likely to be its legitimate owner.

Traditional authentication systems verify a user's identity mainly during login using a username and password. However, after successful login, they generally do not continuously verify who is operating the account.

This project addresses that limitation by analysing the user's unique keyboard typing behaviour, such as key press duration, time between consecutive keystrokes, typing speed, typing rhythm and error-correction patterns.

The system learns an individual's typing behaviour during an enrollment process and uses Machine Learning models to identify deviations during subsequent activity. Based on the calculated risk, it can continue monitoring, increase monitoring frequency or request password re-authentication.

The project initially operates through a website and is being extended into desktop software to support system-wide keyboard monitoring.

---

### 2. Project Objectives

- Provide continuous authentication beyond the initial login.
- Learn individual typing behaviour through enrollment.
- Detect unusual typing patterns using Machine Learning.
- Avoid collecting actual typed text or passwords.
- Apply risk-based authentication responses.
- Provide administrators with session monitoring and security insights.
- Extend authentication monitoring beyond the website to supported desktop applications.
- Maintain a shared user database and authentication system across the website and desktop application.

---

### 3. How the Project Works

**Step 1 – User Authentication**

Users register and log in using their username and password.

**Step 2 – Keystroke Data Collection**

The application records keyboard event identifiers or coarse key classes and key press/release timestamps. It does not need to store the actual words typed.

**Step 3 – Feature Extraction**

Collected keyboard events are grouped into windows and converted into behavioural features, including dwell time, flight time, typing speed, digraph timing and correction patterns.

**Step 4 – User Enrollment**

The system collects 250 valid training windows to establish an enrolled typing profile.

**Step 5 – Machine Learning Analysis**

Isolation Forest and One-Class SVM analyse the extracted features and compare new typing behaviour with the enrolled profile.

**Step 6 – Risk Assessment**

The Risk Engine evaluates recent model outputs and classifies the session into Low, Medium or High risk.

**Step 7 – Security Response**

- Low Risk: Continue normal monitoring.
- Medium Risk: Increase monitoring frequency.
- High Risk: Require password re-authentication and generate a security alert.

**Step 8 – Administrator Monitoring**

Administrators can inspect users, sessions, risk history, alerts and desktop-agent activity.

---

### 4. Main Features Implemented

#### A. User Module
- User registration and login.
- Secure password storage.
- Keystroke enrollment and training.
- Training progress tracking.
- Continuous behavioural monitoring.
- Risk-level display.
- Session timeline and alerts.
- Password re-authentication.
- Profile editing.
- Password change.
- Permanent account deletion.

#### B. Administrator Module
- Admin authentication and dashboard.
- Registered-user directory.
- User search, filtering and sorting.
- User profile and training information.
- Session monitoring and session details.
- Online, offline and idle status indicators.
- Risk history and analytics.
- Security alerts.
- Session lock and termination controls.
- Desktop-agent device/session monitoring.
- CSV security report exports.
- Cross-session behavioural deviation reports.
- Behavioural trend and model-evidence diagnostics.

#### C. Machine Learning and Risk Engine
- Keystroke feature extraction.
- Enrollment-based behavioural profiling.
- Isolation Forest anomaly detection.
- One-Class SVM anomaly detection.
- Combined model voting.
- Risk classification.
- Adaptive monitoring frequency.
- High-risk re-authentication.
- Behavioural deviation analytics.
- Conservative baseline adaptation using validated low-risk samples.

#### D. Desktop Agent and Software Integration
- System-wide keyboard rhythm collection through a visible desktop agent.
- Explicit user consent.
- Start, Pause, Resume and Stop controls.
- Agent heartbeat and connectivity monitoring.
- Desktop session visibility in the admin dashboard.
- Re-authentication support.
- Windows setup and executable packaging scripts.
- Electron desktop application wrapper.
- Local agent status integration with the desktop application.
- Packaging preflight checks.

---

### 5. Technology Stack

| Component | Technology |
|---|---|
| Frontend | React 18, JavaScript, Vite |
| Frontend styling | CSS |
| Backend | Python, FastAPI |
| API server | Uvicorn |
| Data processing | NumPy, Pandas |
| Machine Learning | Scikit-learn |
| ML algorithms | Isolation Forest, One-Class SVM |
| Model persistence | Joblib |
| Authentication | JWT |
| Password security | bcrypt |
| Database | PostgreSQL through Supabase |
| Local development database | SQLite |
| Desktop keyboard capture | Python, pynput |
| Desktop control panel | Tkinter |
| Desktop application | Electron |
| Desktop packaging | PyInstaller, Electron Builder, NSIS |
| Frontend deployment | Vercel |
| Backend deployment | Render |
| Cloud database hosting | Supabase |

**Existing deployment:**
- Frontend: https://keystroke-dynamics-authentication-one.vercel.app
- Backend: https://keystroke-dynamics-authentication-wfuu.onrender.com

The existing Supabase database continues to serve the website and planned desktop application. The desktop conversion does not require replacing or resetting the existing database.

---

### 6. Keystroke Features Analysed

The current feature extraction system calculates 21 behavioural features.

| Feature group | Features |
|---|---|
| Basic timing | Dwell time, dwell spread, flight time, flight spread, typing speed, Backspace ratio |
| Digraph timing | Digraph IQR, same-hand timing, alternate-hand timing |
| Trigraph timing | Trigraph median, IQR, asymmetry |
| Key-specific timing | Space dwell, left-hand dwell, right-hand dwell |
| Typing bursts | Burst length, pause ratio, pause duration |
| Error correction | Backspace run length, delay before correction, delay after correction |

**Collection configuration:**
- Window size: 30 key events.
- Normal step: 15 events.
- Medium-risk step: 5 events.
- Enrollment target: 250 valid windows.
- Extended feature mode: automatically enabled after 100 enrollment windows when using automatic feature selection.

---

### 7. Novelty and Key Contributions

The project's main contribution is combining behavioural biometric authentication with continuous, risk-adaptive monitoring in a privacy-conscious system.

**1. Continuous Behavioural Authentication**

Instead of depending only on login credentials, the system continuously evaluates typing behaviour during an active session.

**2. Privacy-Conscious Keystroke Analysis**

The system focuses on keyboard timing and behavioural patterns rather than storing typed words, sentences or passwords.

**3. Combined One-Class Machine Learning**

Isolation Forest and One-Class SVM are used together to identify deviations from the enrolled user's normal typing behaviour.

**4. Risk-Adaptive Authentication**

The system changes its response based on detected behavioural risk instead of applying the same authentication requirement continuously.

**5. System-Wide Authentication**

The desktop agent extends monitoring beyond the project's website to supported applications across the computer.

**6. Unified Website and Desktop Architecture**

Both interfaces are designed to use the same backend, user accounts, enrolled profiles, risk engine and cloud database.

**7. Administrator-Oriented Security Monitoring**

The project provides session-level risk information, alerts, behavioural deviation analysis and administrative controls.

**8. Conservative Behavioural Baseline Adaptation**

The system can make bounded updates to its descriptive baseline using validated low-risk monitoring samples, while avoiding automatic retraining of the anomaly models from unverified activity.

---

### 8. Development History – Phase 1 to Phase 33

The following is a consolidated summary of the development work. It lists the main implementation milestones rather than every individual code change.

| Phase | Implementation completed |
|---|---|
| 1–7 | Established the foundational authentication application, keyboard event collection, feature extraction, user enrollment, behavioural model training, risk evaluation and initial user/admin workflows. |
| 8 | Added cross-session security summaries and administrator security history. |
| 9 | Added cross-session behavioural deviation analysis. |
| 10 | Added model-evidence diagnostics and behavioural trend analysis. |
| 11 | Added administrator security-response recommendations. |
| 12 | Introduced system-wide desktop keyboard monitoring through a Python agent. |
| 13 | Added the visible desktop control panel and Windows executable build support. |
| 14 | Added desktop-agent health, heartbeat and device-session management for administrators. |
| 15 | Refreshed the website interface across user and administrator areas. |
| 16 | Added administrator user deletion, risk-trend charts and improved dashboard refresh handling. |
| 17 | Implemented self-service username and display-name editing. |
| 18 | Improved authentication responsiveness and database connection efficiency. |
| 19 | Added admin user-directory filters and sorting. |
| 20 | Expanded risk analytics, reporting periods and CSV exports. |
| 21 | Strengthened authentication request validation and failed-login protections. |
| 22 | Improved session lifecycle, heartbeat and stale-session handling. |
| 23 | Completed a major website UI redesign. |
| 24 | Refined interface interactions, dashboards, forms, tables and responsive behaviour. |
| 25 | Added desktop-agent Start, Pause, Resume and Stop controls with privacy safeguards. |
| 26 | Improved desktop-agent pause/resume synchronization and re-authentication reliability. |
| 27 | Added Windows setup checks, virtual-environment installation and companion executable packaging. |
| 28 | Introduced the Electron desktop application wrapper around the existing website. |
| 29 | Improved desktop application integration, backend configuration, single-instance behaviour and agent launching. |
| 30 | Added desktop agent status synchronization and a local status panel. |
| 31 | Integrated desktop-agent status information into the administrator dashboard. |
| 32 | Improved desktop packaging preflight, Python environment setup, executable verification and Windows installer configuration. |
| 33 | Hardened desktop runtime shutdown, Electron IPC access and local agent-status validation. |

**Current development position:** Phase 33 is the latest completed development package. The desktop architecture and packaging workflow have been developed, but a production Windows installer and real-device system-wide capture have not yet been fully validated.

---

### 9. Upcoming Development Phases

The following work is planned and should not be considered completed.

| Upcoming phase | Planned implementation |
|---|---|
| 34 | Desktop authentication and session synchronization with the existing website and backend. |
| 35 | Improve live risk synchronization, admin controls and desktop-agent session integration. |
| 36 | Security and privacy hardening, including credential handling, IPC security and access validation. |
| 37 | Performance, process recovery, connection reliability and resource optimization. |
| 38 | Full regression testing of existing website features, backend APIs and database operations. |
| 39 | Windows end-to-end testing, real keyboard-hook validation, clean installation and desktop workflow testing. |
| 40 | Final deployment, release packaging, documentation, installation instructions and project completion. |

Further work may be added if testing identifies additional issues.

---

### 10. Important Pending Validation

Although the implementation has progressed through Phase 33, the following still require actual validation:

- Building the final Windows installer on a Windows machine.
- Testing global keyboard capture on the target Windows system.
- Verifying pause, resume, stop and re-authentication using real keyboard events.
- Verifying desktop and website session synchronization.
- Testing multiple users and simultaneous sessions.
- Confirming consistent risk decisions between website and desktop monitoring.
- Testing backend disconnection and reconnection.
- Running complete frontend, backend and desktop regression tests.
- Testing installation and uninstallation on a clean Windows machine.

The desktop agent requires explicit consent and remains visible and user-controlled. It does not reliably identify password fields in other applications, so users must pause monitoring before entering passwords or other sensitive information.

---

### 11. Expected Final Outcome

The final system is intended to be a unified continuous authentication platform consisting of:

1. A web application for user enrollment, authentication and monitoring.
2. A desktop application for system-wide keyboard behavioural monitoring.
3. A central FastAPI backend for authentication, feature processing and risk evaluation.
4. A shared Supabase PostgreSQL database for user accounts, profiles, sessions and security records.
5. An administrator dashboard for user, session, risk and security management.

The completed platform will allow users to authenticate through their existing accounts and maintain continuous behavioural verification while using supported applications. Administrators will be able to monitor sessions and respond to suspicious behavioural activity through the central dashboard.

**Project status:** Core website, behavioural authentication, administrator features and desktop integration have been developed through Phase 33. Final desktop packaging, synchronization validation, security testing and end-to-end release work remain.
