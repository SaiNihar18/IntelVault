# Atlas X7 Collaborative Robot Arm: Product Specification

Document version 3.1. The Atlas X7 is a six-axis collaborative robot arm designed to work safely alongside people in assembly, machine tending and inspection applications.

## Mechanical specifications

| Parameter | Atlas X7 | Atlas X7 Mini |
|---|---|---|
| Axes | 6 | 6 |
| Rated payload | 12 kg | 5 kg |
| Reach | 1,300 mm | 900 mm |
| Pose repeatability | ±0.03 mm | ±0.02 mm |
| Arm weight | 34 kg | 19 kg |
| Maximum tool speed | 2 m/s | 1.5 m/s |
| Ingress protection | IP54 | IP54 |

The arm can be mounted on the floor, the ceiling or a wall, at any angle. The base flange follows the ISO 9409-1-80-6-M8 standard, so most third-party grippers fit without an adapter.

## Electrical specifications

Typical power consumption is 350 W during a standard pick-and-place cycle, with a peak of 1,100 W. The arm runs on 100–240 V AC, 50/60 Hz, single phase. The operating temperature range is 0 °C to 45 °C, at a relative humidity of up to 90%, non-condensing.

## Controller and software

The Atlas X7 is driven by the HC-4 controller. The latest firmware release is version 5.2, which added collision-sensitivity profiles and faster trajectory planning. The controller supports ROS 2 Humble, Modbus TCP and EtherNet/IP, and exposes a REST API for integration with manufacturing execution systems.

Programs are created in the Halcyon Studio application, either graphically or in Python. Firmware updates are delivered over the network and can be scheduled during maintenance windows.

## Safety

The Atlas X7 complies with ISO 10218-1 and ISO/TS 15066 for collaborative operation. The safety system is rated PL d, Category 3, and offers 17 configurable safety functions, including joint position limits, speed and force limits, and safety planes. Two emergency stop inputs and two protective stop inputs are available on the controller.

A risk assessment of the complete application is always required before collaborative operation, regardless of the arm's built-in safety functions.

## Cloud telemetry

Optional cloud telemetry sends health data, cycle counts and fault logs to the Halcyon Insight portal. The Halcyon Insight service has an availability target of 99.5% per calendar month. Telemetry can be disabled entirely for customers who require air-gapped installations.

## Warranty and service

Every Atlas X7 includes a standard warranty of 24 months from the date of installation, covering parts and labour. The CarePlus service plan extends the warranty to 5 years and adds a yearly preventive maintenance visit and next-business-day replacement of failed parts.

Recommended preventive maintenance includes checking joint brakes every 6 months and replacing the gearbox lubricant every 20,000 operating hours.

## Ordering

The standard lead time for the Atlas X7 is 8 weeks from order confirmation. The Atlas X7 Mini ships within 4 weeks.
