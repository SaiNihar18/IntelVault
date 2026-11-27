# Information Security Policy

Owner: Chief Information Security Officer, Halcyon Robotics. Applies to all employees, contractors and interns with access to company systems. Violations may lead to disciplinary action up to and including termination.

## Authentication

Passwords must be at least 14 characters long. Halcyon does not force periodic password rotation; a password must be changed only when there is evidence or suspicion of compromise. All employees must store work credentials in Keyward, the company password manager. Reusing a work password on any other website is prohibited.

Multi-factor authentication is mandatory for every company system that supports it. Engineers with administrative access to production systems must use a hardware security key as their second factor; SMS codes are not accepted for production access.

## Data classification

All company data is classified into one of four levels:

- **Public**: approved for external release, such as marketing material and published datasheets.
- **Internal**: day-to-day business information, such as meeting notes and internal wikis.
- **Confidential**: information that could harm the company if disclosed, such as pricing, contracts and unreleased product plans.
- **Restricted**: the most sensitive data, such as customer personal data and firmware signing keys. Restricted data may only be stored in approved encrypted systems and must never be sent by email.

When in doubt, employees should treat data as Confidential until the data owner confirms its classification.

## Devices

All company laptops must use full-disk encryption, which is enforced by device management. Screens must lock automatically after 5 minutes of inactivity. USB mass-storage devices are blocked by default. An exception can be requested through a ticket, must be approved by the Security team, and is valid for 30 days.

Personal devices may access email and chat only through the managed mobile app, and never the source-code repositories.

## Access management

Access follows the principle of least privilege. Managers review the access of their team members every quarter. When an employee leaves the company, all of their access must be revoked within 4 hours of their exit time. Shared accounts are not permitted, except for documented break-glass accounts whose credentials are stored in a sealed vault and rotated after each use.

## Vulnerability management

Security patches must be applied within defined timelines after a fix becomes available: critical vulnerabilities within 7 days, high-severity vulnerabilities within 30 days, and medium-severity vulnerabilities within 90 days. Exceptions require a documented risk acceptance signed by the CISO.

## Incident response

Anyone who suspects a security incident must report it immediately in the #security-incidents channel or by calling the security hotline. Incidents are classified by severity, with the following acknowledgement targets for the on-call security engineer:

- **SEV1** (active breach or production outage caused by an attack): acknowledged within 15 minutes, at any time of day.
- **SEV2** (contained incident with potential data exposure): acknowledged within 1 hour.
- **SEV3** (policy violation or suspicious activity with no evidence of impact): acknowledged by the next business day.

If an incident is confirmed to involve customer personal data, affected customers must be notified within 72 hours of confirmation. Every SEV1 and SEV2 incident requires a written post-incident review within 10 business days.

## Backups

Production databases are backed up daily. Backups are encrypted and retained for 35 days. The infrastructure team performs a full restore test every quarter and records the result in the compliance tracker.

## Security awareness

All staff complete security awareness training during onboarding and then once a year. The Security team runs simulated phishing exercises every month. Employees who report a simulated phishing email within an hour receive recognition in the monthly security newsletter.
