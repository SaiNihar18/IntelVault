# IT Support Runbook

Internal guide for the IT helpdesk and for employees solving common problems themselves. The helpdesk is open from 08:00 to 20:00 IST on weekdays and can be reached on internal extension 4357 or through the ticket portal.

## Accounts and passwords

Accounts for new joiners are created 2 business days before their start date, once People Operations has confirmed the joining date. The manager receives the temporary credentials and hands them over on day one.

Employees can reset a forgotten password through the self-service portal after verifying with their registered phone. After 5 failed sign-in attempts, an account is locked and automatically unlocks after 30 minutes. The helpdesk can unlock it sooner after verifying the employee's identity by video call.

## VPN

Remote access uses the Tunnelgate VPN client. Common problems:

- **Error 809 (connection blocked):** the local network is blocking VPN traffic. Switch to a mobile hotspot to confirm. If it works there, the employee should use the hotspot or contact their internet provider.
- **Tunnelgate connects but internal sites do not load:** reset the client profile by running `tg reset --profile corp`, then reconnect.
- **Certificate expired:** the device certificate renews automatically when the laptop connects to the office network. Remote employees should raise a ticket for a manual renewal.

## Wi-Fi

The office network HALCYON-CORP uses certificate-based authentication and works automatically on company laptops. Visitors should use HALCYON-GUEST. Reception issues guest vouchers, which are valid for 8 hours.

## Laptops

Standard laptops are refreshed every 4 years. Engineering laptops are refreshed every 3 years because of their heavier workloads. Employees receive an email two months before their refresh date to choose a model.

If a laptop is lost or stolen, the employee must report it to IT and to the Security team within 1 hour of noticing. IT will lock the device remotely and wipe it as soon as it connects to the internet. A police report is required for stolen devices.

## Software requests

Software that is not in the self-service catalogue must be requested through the ticket portal. Requests are reviewed for licence cost and security, and a decision is made within 3 business days. Open-source tools still need a request, so that the licence can be checked.

## Printers

Printing uses follow-me printing: send the job to the HALCYON-PRINT queue and release it at any office printer by tapping an access card. Jobs that are not released within 24 hours are deleted automatically.

## Escalation

If the helpdesk cannot resolve a problem within 1 business day, the ticket is escalated to the second-line IT team. Problems that stop a whole team from working are treated as priority incidents and are escalated immediately.
