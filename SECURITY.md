# Security Policy

## Supported Versions

Security fixes are provided on the latest release line.

## Reporting a Vulnerability

Please open a private security report through your hosting platform security
advisory feature when available.

Include:
- A clear description of the issue
- Reproduction steps
- Impact assessment
- Suggested mitigation (if known)

## Security Notes

This project enforces read-only query validation and query construction
sanitization helpers, but it is not a full SQL policy engine.
Deploy with least privilege Snowflake roles and monitor account activity.
