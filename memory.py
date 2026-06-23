class MemoryManager:
    def __init__(self):
        self.history = []
        self.customer_context = {
            "name": None,
            "phone": None,
            "email": None,
            "purpose": None,
            "appointment_date": None,
            "appointment_time": None,
            "confirmation_code": None,
            "authenticated": False,
            "appointment": None,
            "escalate": False,
            "flow": "IDLE"
        }

    def add_user_message(self, content: str):
        self.history.append({"role": "user", "content": content})

    def add_agent_message(self, content: str):
        self.history.append({"role": "agent", "content": content})

    def update_context(self, key: str, value):
        self.customer_context[key] = value

    def get_context(self, key: str):
        return self.customer_context.get(key)

    def needs_escalation(self) -> bool:
        return self.customer_context.get("escalate", False)

    def get_last_user_message(self) -> str:
        for msg in reversed(self.history):
            if msg["role"] == "user":
                return msg["content"]
        return ""

    def get_prompt_context(self) -> str:
        ctx = self.customer_context
        lines = [f"CURRENT ACTIVE FLOW: {ctx['flow']}", "", "KNOWN CUSTOMER DETAILS:"]

        fields = ["name", "phone", "email", "purpose", 
                  "appointment_date", "appointment_time", 
                  "confirmation_code", "authenticated"]

        for field in fields:
            value = ctx.get(field)
            lines.append(f"- {field}: {value if value is not None else 'Not collected yet'}")

        if ctx.get("appointment"):
            appt = ctx["appointment"]
            lines.append("")
            lines.append("FETCHED APPOINTMENT FROM DATABASE:")
            lines.append(f"- Name: {appt.get('name')}")
            lines.append(f"- Date: {appt.get('appointment_date')}")
            lines.append(f"- Time: {appt.get('appointment_time')}")
            lines.append(f"- Purpose: {appt.get('purpose')}")
            lines.append(f"- Status: {appt.get('status')}")
            lines.append(f"- Reschedule Count: {appt.get('reschedule_count')}")
            lines.append(f"- Confirmation Code: {appt.get('confirmation_code')}")

        return "\n".join(lines)