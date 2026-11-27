# Ferry AMR Operations Guide

This guide is for site operators and maintenance technicians running Ferry autonomous mobile robots (AMRs) in warehouses and factories.

## Overview

Ferry is an autonomous mobile robot that moves pallets, carts and racks between stations without fixed tracks. Each unit has a rated payload of 600 kg and a maximum driving speed of 1.5 m/s. In shared areas with people, the speed is automatically limited to 0.8 m/s.

A fully charged Ferry runs for up to 8 hours under a typical load. Opportunity charging at a docking station takes the battery from 0 to 80% in 45 minutes.

## Navigation

Ferry navigates with lidar-based SLAM and does not need floor markers or magnetic tape. Aisles must be at least 1.2 metres wide for a Ferry to pass, and 2.4 metres wide for two units to pass each other. Glass walls and highly reflective surfaces should be marked with matt tape at sensor height, because they can confuse the lidar.

Routes, stations and traffic rules are configured in Harbor, the fleet management software. Harbor assigns jobs to the nearest available robot and sends robots to charge automatically when the battery drops below 20%.

## Daily pre-shift checks

Before every shift, operators must complete the following checks on each robot:

1. Press the front bumper and confirm that the robot stops.
2. Press each emergency stop button and confirm that the robot stops and reports the stop in Harbor.
3. Inspect the drive wheels for cuts, debris or flat spots.
4. Wipe the lidar sensor window with a dry microfibre cloth.

A robot that fails any check must be taken out of service in Harbor until it is repaired.

## Error codes

| Code | Meaning | Operator action |
|---|---|---|
| E-104 | Lidar obstruction | Clean the lidar sensor window and remove any object within 30 cm of the sensor. |
| E-221 | Battery temperature high | Stop the robot, move it out of the traffic lane and let it cool for 30 minutes before resuming. |
| E-310 | Localisation lost | Drive the robot manually to a known docking station and re-run localisation from Harbor. |
| E-402 | Drive motor overcurrent | Check for an overloaded or unbalanced payload. If the error repeats, contact maintenance. |
| E-515 | Network connection lost | The robot finishes its current job and waits. Check Wi-Fi coverage at the robot's location. |

## Maintenance

Drive wheels must be replaced every 5,000 km of travel, or earlier if damaged. The battery pack is designed for 1,500 full charge cycles, after which it should be replaced. Harbor tracks both distance and charge cycles and raises a maintenance alert when a limit is near.

Only trained technicians may open the robot's chassis. Before any maintenance, the robot must be switched off with the main switch and the battery isolator must be locked out.

## Safety zones

Sites can define slow zones, no-go zones and one-way aisles in Harbor. A Ferry will never enter a no-go zone, even when manually commanded, unless a supervisor overrides it with a PIN.
