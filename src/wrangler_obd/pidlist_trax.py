"""Every published PID found for the 2019 Chevrolet Trax and GM cars like it that the logger does not read yet.

``pidsearch.py`` asks for each one during normal drives. An entry is only a candidate: it comes from
another car's list, and its formula is unproven until it is checked on this car.

Collected 2026-12-28 from:

* OBDb (https://github.com/OBDb), licensed CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/):
  the Chevrolet-Trax set for all years and 79 other GM sets. Changed here: merged over the cars, and
  newer 29-bit addresses turned into this car's (DA11 = 7E0, DA18 = 7E2, DA40 = 241, DA28 = 243,
  DA17 and DA1D = 7E4, DACB = 7E7, DA1A = 7E0 and 241). What is listed at 7E1, the transmission of
  other GM cars, is asked at 7E2 too. These entries stay under CC BY-SA 4.0.
* gmtnation.com, "More PIDs for Torque App": the forum's own finds, and the list GM's scan tool used on
  an Opel Astra J with the Trax's 1.4T engine.
* Torque's GM set and lists published on GitHub: AngryCaffeine/GM-_OBD_2PIDs, nbrookes80-spec/noddy,
  ViolentPoo/gm-c1xx-wican-research, alm4096 (Holden), weissvv/CarLab (Cruze and Mokka), janimm/RealDash-extras,
  nitrogen76/GMT800, mdc159/sierra-auto, cheeseprince/obd-gauge-cluster, trepidity/obd2-dash,
  jtn0123/VoltTracker. Where no computer was named, both the engine and the transmission are asked.
* radiohound/obd-discover: every item a Silverado HD answered, without names (``UNNAMED``).
* The standard PIDs the car itself listed on 2026-12-28 that ``pids.py`` does not decode.

Left out: OBDb's Opel-Corsa set (Peugeot-type addresses), a Nissan list that shares these numbers, two PIDs
for the older one-wire bus, and direct memory reads (service 23), which the read-only gate refuses.
"""

#: One per line: order (0 asked first) | computer | request | name | formula | where it is listed.
#: Formula, for each name in turn: first bit:number of bits (s: signed) * scale + offset, then the unit.
#: "eq" is a formula in the list's own words, where A is the first byte.
NAMED = """\
0|7E0|0101|Malfunction indicator lamp; Number of DTCs stored in this ECU; Comprehensive component monitoring ready; Fuel system monitoring ready; Misfire monitoring ready; Comprehensive component monitoring supported; Fuel system monitoring supported; Misfire monitoring supported; EGR system monitoring support|0:1*1+0 offon; 1:7*1+0 scalar; 9:1*1+0 yesno; 10:1*1+0 yesno; 11:1*1+0 yesno; 13:1*1+0 noyes; 14:1*1+0 noyes; 15:1*1+0 noyes; 16:1*1+0 noyes; 17:1*1+0 noyes; 18:1*1+0 noyes; 19:1*1+0 noyes; 20:1*1+0 noyes; 21:1*1+0 noyes; 22:1*1+0 noyes; 23:1*1+0 noyes; 24:1*1+0 yesno; 25:1*1+0 yesno; 26:1*1+0 yesno; 27:1*1+0 yesno; 28:1*1+0 yesno; 29:1*1+0 yesno; 30:1*1+0 yesno; 31:1*1+0 yesno; 12:1*1+0|SAE J1979
0|7E0|010A|Fuel pressure|0:8*3+0 kilopascal|SAE J1979
0|7E0|0113|02S Bank 2, Sensor 4 present; 02S Bank 2, Sensor 3 present; 02S Bank 2, Sensor 2 present; 02S Bank 2, Sensor 1 present; 02S Bank 1, Sensor 4 present; 02S Bank 1, Sensor 3 present; 02S Bank 1, Sensor 2 present; 02S Bank 1, Sensor 1 present|0:1*1+0 noyes; 1:1*1+0 noyes; 2:1*1+0 noyes; 3:1*1+0 noyes; 4:1*1+0 noyes; 5:1*1+0 noyes; 6:1*1+0 noyes; 7:1*1+0 noyes|SAE J1979
0|7E0|011C|OBD requirements to which vehicle is designed|0:8*1+0|SAE J1979
0|7E0|0132|Evap system vapor pressure|0:16s*0.00025+0 kilopascal|SAE J1979
0|7E0|0141|Comprehensive component monitoring completed; Fuel system monitoring completed; Misfire monitoring completed; Comprehensive component monitoring enabled; Fuel system monitoring enabled; Misfire monitoring enabled; EGR system monitoring; Oxygen sensor heater monitoring; Oxygen sensor monitoring; A/C|9:1*1+0 yesno; 10:1*1+0 yesno; 11:1*1+0 yesno; 13:1*1+0 noyes; 14:1*1+0 noyes; 15:1*1+0 noyes; 16:1*1+0 noyes; 17:1*1+0 noyes; 18:1*1+0 noyes; 19:1*1+0 noyes; 20:1*1+0 noyes; 21:1*1+0 noyes; 22:1*1+0 noyes; 23:1*1+0 noyes; 24:1*1+0 yesno; 25:1*1+0 yesno; 26:1*1+0 yesno; 27:1*1+0 yesno; 28:1*1+0 yesno; 29:1*1+0 yesno; 30:1*1+0 yesno; 31:1*1+0 yesno; 12:1*1+0|SAE J1979
0|7E0|014F|Maximum value for equivalence ratio; Maximum value for oxygen sensor voltage; Maximum value for oxygen sensor current; Maximum value for intake manifold absolute pressure (MAP)|0:8*1+0 scalar; 8:8*1+0 volts; 16:8*1+0 milliamps; 24:8*10+0 kilopascal|SAE J1979
0|7E0|0151|Type of fuel currently being used by the vehicle|0:8*1+0|SAE J1979
0|7E0|0168|IAT Bank 2, Sensor 3 supported; IAT Bank 2, Sensor 2 supported; IAT Bank 1, Sensor 1 supported; IAT Bank 1, Sensor 3 supported; IAT Bank 1, Sensor 2 supported; IAT Bank 1, Sensor 1 supported; Intake air temperature, bank 1, sensor 1; Intake air temperature, bank 1, sensor 2; Intake air temperature,|2:1*1+0 noyes; 3:1*1+0 noyes; 4:1*1+0 noyes; 5:1*1+0 noyes; 6:1*1+0 noyes; 7:1*1+0 noyes; 8:8*1+-40 celsius; 16:8*1+-40 celsius; 24:8*1+-40 celsius; 32:8*1+-40 celsius; 40:8*1+-40 celsius; 48:8*1+-40 celsius|SAE J1979
0|7E0|0900|List of vehicle information items||SAE J1979
0|7E0|0904|Calibration IDs||SAE J1979
0|7E0|0906|Calibration verification numbers||SAE J1979
0|7E0|0908|In-use performance counters||SAE J1979
0|7E0|090A|Computer name||SAE J1979
0|7E2|0101|Status since codes cleared as this computer reports it||SAE J1979
0|7E2|010A|Fuel pressure as this computer reports it|0:8*3+0 kPa|SAE J1979
0|7E2|0142|Control module voltage as this computer reports it|0:16*0.001+0 volts|SAE J1979
0|7E3|0101|Status since codes cleared as this computer reports it||SAE J1979
0|7E3|010A|Fuel pressure as this computer reports it|0:8*3+0 kPa|SAE J1979
0|7E3|0142|Control module voltage as this computer reports it|0:16*0.001+0 volts|SAE J1979
1|7E0|22000D|Vehicle speed|0:8*1+0 kilometersPerHour|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 63 more
1|7E0|220010|Mass airflow sensor|0:16*0.01+0 gramsPerSecond|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
1|7E0|22002F|Fuel remaining|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
1|7E0|220042|M control module voltage|0:16*0.001+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
1|7E0|220052|Ethanol content of fuel|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
1|7E0|221124|Brake pedal position circuit signal|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 41 more
1|7E0|221141|Ignition 1 voltage|0:8*0.1+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 65 more
1|7E0|221144|Cabin A/C high side sensor voltage|0:8*0.02+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 48 more
1|7E0|221145|Heated oxygen sensor|0:8*1+0 millivolts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 62 more
1|7E0|22114B|Exhaust gas recirculation voltage|0:8*0.01960784314+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
1|7E0|2211A1|Time since engine start|0:16*1+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 62 more
1|7E0|2211A6|Knock retard|0:8*0.22+0 degrees|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 63 more
1|7E0|2211EC|Misfires, current, cylinder 7|0:8*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-Lucerne and 38 more
1|7E0|2211ED|Misfires, current, cylinder 8|0:8*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-Lucerne and 38 more
1|7E0|221200|Total misfire|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
1|7E0|2212C3|Injector duty cycle bank 1|0:16*0.015+0 milliseconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 62 more
1|7E0|22135F|MIL cause|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 45 more
1|7E0|2213AF|Cooling fan motor command|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 57 more
1|7E0|221470|Engine oil pressure|0:8*4+0 kilopascal|OBDb/Chevrolet-Sonic, OBDb/Chevrolet-Trailblazer, OBDb/Buick-Enclave and 53 more
1|7E0|221940|Transmission fluid temperature, variant 1|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 70 more
1|7E0|221C1B|Calculated engine oil pressure|0:8*4+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 52 more
1|7E0|221C47|14V power module set point voltage|0:8*0.1+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 36 more
1|7E0|222020|MIL status|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 46 more
1|7E0|222067|Cruise control status|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 45 more
1|7E0|22207E|Ignition power mode|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 41 more
1|7E0|2220D0|Ignition input on/off/start|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 41 more
1|7E0|22232C|Ambient air temperature 2|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 44 more
1|7E0|222344|Engine oil absolute pressure|0:8*4+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 53 more
1|7E0|222345|Engine oil pressure|0:8*4+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 53 more
1|7E0|222434|Axle torque driver requested|0:16*1+-22534 newtonMeters|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 41 more
1|7E0|22247A|Hood switch|0:8*0.01960784314+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 39 more
1|7E0|222810|Throttle position calculated|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 38 more
1|7E0|223201|Current gear, variant 3|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
1|7E0|22328A|Boost pressure: desired|0:16*0.01+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 57 more
1|7E0|223318|Engine oil pressure control solenoid valve command|0:1*1+0 offon|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 55 more
1|7E0|22905C|Hood position|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 39 more
1|7E2|221124|Brake pedal position circuit signal|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 24 more
1|7E2|221141|Ignition voltage|0:8*0.1+0 volts|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 30 more
1|7E2|221942|Output shaft speed|0:8*0.25+0 rpm|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 33 more
1|7E2|2219A1|Gear ratio|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 25 more
1|7E2|2219D4|Clutch slip, AT C3, ring|0:16s*0.25+0 rpm|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 39 more
1|7E2|22242C|Brake torque|0:16s*0.25+0 newtonMeters|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 27 more
1|7E2|222434|Axle torque driver requested|0:16*1+-22534 newtonMeters|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 26 more
1|7E2|22280D|Transmission fluid temperature, variant 6|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 46 more
1|7E2|222862|Transmission pressure|0:16s*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Cruze and 28 more
1|241|224005|Front left tire sensor ID|0:32*1+0 hex|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 47 more
1|241|224006|Front right tire sensor ID|0:32*1+0 hex|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 47 more
1|241|224007|Rear right tire sensor ID|0:32*1+0 hex|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 47 more
1|241|224008|Rear left tire sensor ID|0:32*1+0 hex|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 47 more
2|7E0|22005C|Engine oil temperature|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|22005E|Fuel consumption rate|0:16*0.05+0 liters|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|22009D|Total fuel consumption rate|0:16*0.02+0 gramsPerSecond|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|221161|Outside air temperature|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 58 more
2|7E0|221170|Evaporative emissions purge|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|221172|Idle air control position|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221192|Desired idle speed|0:8*12.5+0 rpm|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221193|Injector pulse width, cylinder 1|0:16*0.0152590219+0 milliseconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|221194|Fuel injection, cylinder 2|0:16*0.0152590219+0 milliseconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221195|Fuel injection, cylinder 3|0:16*0.0152590219+0 milliseconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221196|Fuel injection, cylinder 4|0:16*0.0152590219+0 milliseconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|22119D|Barometric pressure, V8|0:8*1+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 55 more
2|7E0|22119E|Air/fuel ratio, commanded|0:8*0.1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|22119F|Remaining oil life|0:8*1+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 62 more
2|7E0|221251|Barometric pressure, V6|0:8*1+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 51 more
2|7E0|22125D|Knock retard, alternate|0:8*1+0 degrees|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|22125E|Knock sensor active counter|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 58 more
2|7E0|221538|Intake air temperature 2|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 58 more
2|7E0|22162F|Balance rate, cylinder 1|0:16*0.015625+-512 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|221630|Balance rate, cylinder 2|0:16*0.015625+-512 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|221631|Balance rate, cylinder 3|0:16*0.015625+-512 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|221632|Balance rate, cylinder 4|0:16*0.015625+-512 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|221991|Torque converter clutch slip speed|0:16s*0.125+0 rpm|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 62 more
2|7E0|221992|Last shift time|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 62 more
2|7E0|221993|1-2 shift time|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221994|2-3 shift time|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221995|3-4 shift time|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 61 more
2|7E0|221997|1-2 shift error|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|221998|2-3 shift error|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|221999|3-4 shift error|0:8*0.025+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|22199A|Current gear|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 69 more
2|7E0|22199E|Pressure control solenoid current, actual|0:8*1+0 milliamps|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|22199F|Pressure control solenoid current, reference|0:8*1+0 milliamps|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 60 more
2|7E0|2219DE|Engine torque|0:16*1+0 newtonMeters|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 58 more
2|7E0|22203F|Engine torque|0:16*0.25+0 newtonMeters|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 57 more
2|7E0|2220AC|Fuel injection, cylinder 1|0:16*0.001+0 milliseconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 57 more
2|7E0|222364|Active grille shutter position command|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 41 more
2|7E0|222366|Active grille shutter position|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 41 more
2|7E0|22239B|Active grille cold temperature mode|0:8*1+0 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 41 more
2|7E0|22248E|Left front tire pressure|0:8*1+0 psi|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 36 more
2|7E0|22248F|Right front tire pressure|0:8*1+0 psi|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 34 more
2|7E0|222490|Right rear tire pressure|0:8*1+0 psi|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 36 more
2|7E0|222491|Left rear tire pressure|0:8*1+0 psi|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 36 more
2|7E0|2224AC|Battery thermal conditioning inactive time|0:16*2+0 seconds|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Sonic and 20 more
2|7E0|2230AD|Charge air cooler temperature sensor 1|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 55 more
2|7E0|2230AE|Charge air cooler temperature sensor 2|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 55 more
2|7E0|223218|Fuel temperature|0:8*0.5+0 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 57 more
2|7E0|2236A7|Air filter life remaining|0:8*1+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|2237A7|Engine oil pressure, desired|0:8*4+0 kilopascal|OBDb/Chevrolet-Trax, OBDb/Buick, OBDb/Cadillac-CT5 and 14 more
2|7E0|223812|Cooling fan command|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 46 more
2|7E0|224DC0|Engine oil life remaining|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 59 more
2|7E0|22F432|Fuel tank pressure|0:16*3e-05+0 psi|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 58 more
2|7E2|221B30|Current gear|0:8*1+-3 scalar|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 48 more
2|7E2|222851|Clutch slip, AT C1, ring|0:16s*0.25+0 rpm|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 35 more
2|7E2|22295A|Transmission fluid temperature, filtered|0:8*1+-40 celsius|OBDb/Chevrolet-Trax, OBDb/Buick-Encore, OBDb/Chevrolet-Aveo and 45 more
3|7E0|220004|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220005|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, alm4096 Holden, obd-gauge-cluster and 1 more
3|7E0|220006|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220007|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22000B|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22000C|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22000E|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, alm4096 Holden, obd-discover Silverado HD
3|7E0|22000F|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, alm4096 Holden, obd-discover Silverado HD
3|7E0|220014|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, gmtnation, obd-discover Silverado HD
3|7E0|220015|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, gmtnation, obd-discover Silverado HD
3|7E0|22001F|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22002E|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220030|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220031|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220033|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220044|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|220046|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|221123|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T
3|7E0|221127|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T
3|7E0|221128|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T
3|7E0|221130|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T
3|7E0|221131|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, gmtnation, AngryCaffeine Cavalier and 2 more
3|7E0|221171|Exhaust gas recirculation duty cycle|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Sonic, OBDb/Chevrolet-Trailblazer, OBDb/Buick-Enclave and 44 more
3|7E0|221190|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, gmtnation, AngryCaffeine Cavalier
3|7E0|2211B2|alt duty|eq A * 100 / 255|CarLab Cruze/Mokka
3|7E0|2211C9|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T
3|7E0|2211EA|Misfires, current, cylinder 5|0:8*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-LaCrosse and 51 more
3|7E0|2211EB|Misfires, current, cylinder 6|0:8*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-LaCrosse and 51 more
3|7E0|2211F8|Misfire history, cylinder 5|0:16*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-LaCrosse and 46 more
3|7E0|2211F9|Misfire history, cylinder 6|0:16*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-LaCrosse and 46 more
3|7E0|2211FA|Misfire history, cylinder 7|0:16*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-Lucerne and 35 more
3|7E0|2211FB|Misfire history, cylinder 8|0:16*1+0 scalar|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-Lucerne and 35 more
3|7E0|221232|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|221233|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|2212B1|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, gmtnation, obd-discover Silverado HD
3|7E0|2212C4|Injector duty cycle bank 2|0:16*0.015+0 milliseconds|OBDb/Chevrolet-Sonic, OBDb/Buick-Enclave, OBDb/Buick-LaCrosse and 50 more
3|7E0|22131F|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22136C|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|221433|boost kpa|eq U16(A,B) * 0.039|CarLab Cruze/Mokka
3|7E0|22148D|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22150C|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|221523|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22153E|Engine oil temperature 2|0:8*1+-40 celsius|OBDb/Chevrolet-Sonic, OBDb/Chevrolet-Trailblazer, OBDb/Buick-Enclave and 43 more
3|7E0|221C38|14V power module set point|0:8*0.3921568627+0 percent|OBDb/Chevrolet-Aveo, OBDb/Chevrolet-Cruze-Limited, OBDb/Chevrolet-Cruze and 32 more
3|7E0|221C39|14V auxiliary power module enable command|0:8*0.0078125+0 scalar|OBDb/Chevrolet-Aveo, OBDb/Chevrolet-Cruze-Limited, OBDb/Chevrolet-Cruze and 32 more
3|7E0|221C43|Power electronics coolant temperature|0:8*1+-40 celsius|OBDb/Chevrolet-Sonic, OBDb/Buick-Envision, OBDb/Buick and 15 more
3|7E0|222006|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22205A|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|222070|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|222072|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|2220D4|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|2220EE|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|222301|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|222320|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|222321|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22247D|Listed for the same 1.4T engine (GDS2, Opel Astra J), no name published||gmtnation: Astra J 1.4T
3|7E0|22328B|Turbo wastegate solenoid command|0:8*0.3921568627+0 percent|gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|22328D|Turbo bypass solenoid command|0:8*0.3921568627+0 percent|gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|7E0|223298|Boost pressure sensor|0:16*0.01+0 kPa|gmtnation: Astra J 1.4T, obd-discover Silverado HD
3|760|224051|Front left wheel speed|0:8*1+0 kilometersPerHour|OBDb/Chevrolet-Trailblazer, OBDb/Buick, OBDb/Cadillac-ELR and 10 more
3|760|224052|Front right wheel speed|0:8*1+0 kilometersPerHour|OBDb/Chevrolet-Trailblazer, OBDb/Buick, OBDb/Cadillac-ELR and 10 more
3|760|224053|Rear right wheel speed|0:8*1+0 kilometersPerHour|OBDb/Chevrolet-Trailblazer, OBDb/Buick, OBDb/Cadillac-ELR and 10 more
3|760|224054|Rear left wheel speed|0:8*1+0 kilometersPerHour|OBDb/Chevrolet-Trailblazer, OBDb/Buick, OBDb/Cadillac-ELR and 10 more
3|7E1|221940|Transmission fluid temperature, variant 3|0:8*1+-40 celsius|OBDb/Buick-Enclave, OBDb/Buick-Envision, OBDb/Buick and 19 more
4|7E0|220078|Diesel particulate filter, exhaust gas temperature 4|56:16*0.1+-40 celsius|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 13 more
4|7E0|221197|Fuel injection, cylinder 5|0:16*0.0152590219+0 milliseconds|OBDb/Buick-Enclave, OBDb/Buick-LaCrosse, OBDb/Buick and 43 more
4|7E0|221198|Fuel injection, cylinder 6|0:16*0.0152590219+0 milliseconds|OBDb/Buick-Enclave, OBDb/Buick-LaCrosse, OBDb/Buick and 44 more
4|7E0|221199|Injector pulse width, cylinder 7|0:16*0.0152590219+0 milliseconds|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ATS and 33 more
4|7E0|22129A|Injector pulse width, cylinder 8|0:16*0.0152590219+0 milliseconds|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ATS and 30 more
4|7E0|221633|Balance rate, cylinder 5|0:16*0.015625+-512 scalar|OBDb/Buick-Enclave, OBDb/Buick-LaCrosse, OBDb/Buick and 42 more
4|7E0|221634|Balance rate, cylinder 6|0:16*0.015625+-512 scalar|OBDb/Buick-Enclave, OBDb/Buick-LaCrosse, OBDb/Buick and 42 more
4|7E0|221635|Balance rate, cylinder 7|0:16*0.015625+-512 scalar|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ATS and 33 more
4|7E0|221636|Balance rate, cylinder 8|0:16*0.015625+-512 scalar|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ATS and 33 more
4|7E0|2220AD|Fuel injection, cylinder 2|0:16*0.0001+0 milliseconds|OBDb/Buick, OBDb/Cadillac-CT5, OBDb/Cadillac-Escalade and 13 more
4|7E0|2220AE|Fuel injection, cylinder 3|0:16*0.0001+0 milliseconds|OBDb/Buick, OBDb/Cadillac-CT5, OBDb/Cadillac-Escalade and 13 more
4|7E0|2220AF|Fuel injection, cylinder 4|0:16*0.0001+0 milliseconds|OBDb/Buick, OBDb/Cadillac-CT5, OBDb/Cadillac-Escalade and 13 more
4|7E0|2220B0|Fuel injection, cylinder 5|0:16*0.0001+0 milliseconds|OBDb/Buick, OBDb/Cadillac-CT5, OBDb/Cadillac-Escalade and 13 more
4|7E0|2220B1|Fuel injection, cylinder 6|0:16*0.0001+0 milliseconds|OBDb/Buick, OBDb/Cadillac-CT5, OBDb/Cadillac-Escalade and 13 more
4|7E0|2220B3|Fuel injection, cylinder 8|0:16*0.001+0 milliseconds|OBDb/Buick, OBDb/Cadillac-ATS, OBDb/Cadillac-CT4 and 27 more
4|7E0|2220F3|Diesel particulate filter, engine run time since last regeneration|0:16*0.1333333333+0 minutes|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|2220F5|Diesel particulate filter, calculated flow resistance [kpa/(l/s)]|0:8*0.01+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Silverado-1500 and 10 more
4|7E0|2220F7|Diesel particulate filter, average distance between regeneration events|0:16*1+0 kilometers|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|2220F8|Diesel particulate filter, average filter inlet temperature during regeneration|0:16*0.1+-40 celsius|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|2220F9|Diesel particulate filter, average regeneration duration|0:16*0.03112840467+0 seconds|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 11 more
4|7E0|223035|Diesel particulate filter, pressure sensor|0:16*0.00152590219+0 percent|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 11 more
4|7E0|223039|Diesel particulate filter, distance since last regeneration|0:16*1+0 kilometers|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|22303A|Diesel particulate filter, exhaust gas temperature 1|0:16*0.1+-40 celsius|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|22303B|Diesel particulate filter, exhaust gas temperature 2|0:16*0.1+-40 celsius|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|22303E|Diesel particulate filter, regeneration reason|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Silverado-1500 and 10 more
4|7E0|22304B|Diesel particulate filter, number of completed regeneration events|0:16*1+0 scalar|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|2230A9|Diesel particulate filter, exhaust gas temperature 3|0:16*0.1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Silverado-1500 and 11 more
4|7E0|2230AB|Diesel particulate filter, exhaust gas temperature 5|0:16*0.1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Silverado-1500 and 10 more
4|7E0|223372|Particulate matter sensor temperature|0:16*0.1+0 celsius|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 16 more
4|7E0|223375|Diesel particulate filter, regeneration status|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Silverado-1500 and 10 more
4|7E0|2234D8|Particulate filter pressure; Diesel particulate filter, pressure|0:16*0.01+0 kilopascal; 0:16s*0.01+0 kilopascal|OBDb/Buick, OBDb/Cadillac-CT4, OBDb/Cadillac-Escalade and 14 more
4|7E0|2234D9|Diesel particulate filter, corrected pressure|0:16s*0.01+0 kilopascal|OBDb/Buick, OBDb/Cadillac-Escalade, OBDb/Cadillac and 14 more
4|7E0|223635|Particulate matter sensor soot accumulation|0:16s*0.01+0 percent|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 16 more
4|7E0|22448F|Odometer|0:32*0.015625+0 kilometers|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 19 more
4|7E2|221C24|MG voltage 2|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E2|221C26|Motor inverter temperature sensor 1|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|221C28|Motor inverter temperature sensor 2|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|221C2A|Motor inverter temperature sensor 3|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|22207E|Ignition power mode|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|2220D0|Ignition input on/off/start|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|222411|State of charge raw 2; Battery pack state of charge raw LD 2|0:8*0.3921568627+0 scalar; 0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E2|222414|High voltage current|0:16s*0.05+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 7 more
4|7E2|222416|Battery temperature 2416|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E2|222417|Battery temperature 2417|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E2|222426|Regen braking axle torque request|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222429|High voltage volts|0:16s*0.015625+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 5 more
4|7E2|22242B|Regen braking axle torque predicted|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222487|EV trip this drive cycle|0:16s*0.01+0 kilometers|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 5 more
4|7E2|22248C|Contactor open reason history 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|22248D|Contactor open reason history 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|22248E|Contactor open reason history 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 6 more
4|7E2|22248F|Contactor open reason history 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|222490|Contactor open reason history 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 6 more
4|7E2|222491|Contactor open reason history 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 6 more
4|7E2|222492|Contactor open reason history 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222493|Contactor open reason history 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222810|Throttle position calculated|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222881|Motor inverter active|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222883|Motor-generator A current|0:16s*0.1+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E2|222884|Motor-generator B current|0:16s*0.1+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E2|222885|Motor-generator A voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E2|222886|Motor-generator B voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E2|222889|Gear, AT position|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-CT4, OBDb/Cadillac-CT5 and 12 more
4|7E2|22288A|Transmission torque requested|0:16*1+-22534 newtonMeters|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2228CB|Motor temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E2|2228CD|Motor position sensor offset learn status|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2228CF|Motor controller positive isolation voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2228D0|Motor controller negative isolation voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2228DE|Motor phase U current|0:16s*0.04+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2228E1|Motor phase V current|0:16s*0.04+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2228E4|Motor phase W current|0:16s*0.04+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|222C05|Transmission fluid pump, auxiliary|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C3|Internal mode switch 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C4|Internal mode switch 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C5|Internal mode switch 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C6|Internal mode switch 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C7|Internal mode switch 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C8|Internal mode switch 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233C9|Internal mode switch 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233CA|Internal mode switch 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233CB|Internal mode switch 9|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233CC|Internal mode switch 10|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2233CD|Internal mode switch 11|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236EE|One pedal disengage history 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236EF|One pedal disengage history 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F0|One pedal disengage history 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F1|One pedal disengage history 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F2|One pedal disengage history 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F3|One pedal disengage history 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F4|One pedal disengage history 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F5|One pedal disengage history 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F6|One pedal driving inhibit history 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F7|One pedal driving inhibit history 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F8|One pedal driving inhibit history 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236F9|One pedal driving inhibit history 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236FA|One pedal driving inhibit history 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236FB|One pedal driving inhibit history 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236FC|One pedal driving inhibit history 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E2|2236FD|One pedal driving inhibit history 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|241|2240E5|Traction battery coolant temperature 1|0:16*0.03125+0 celsius|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|2240E6|Traction battery coolant temperature 2|0:16*0.03125+0 celsius|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|224124|Traction battery temperature sensor B|0:16*0.03125+0 celsius|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|224127|Traction battery temperature sensor A|0:16*0.03125+0 celsius|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|224149|Charge station pilot current|0:16*0.1+0 amps|OBDb/Buick, OBDb/Cadillac-CT5, OBDb/Cadillac-LYRIQ and 8 more
4|241|22416C|Traction battery group 1 voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|22416D|Traction battery group 2 voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|22416E|Traction battery group 3 voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|22434F|Traction battery temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 6 more
4|241|22448F|Odometer|0:32*0.015625+0 kilometers|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 22 more
4|243|224A7A|Front left wheel speed; Front right wheel speed; Rear left wheel speed; Rear right wheel speed|0:8*1+0 kilometersPerHour; 8:8*1+0 kilometersPerHour; 16:8*1+0 kilometersPerHour; 24:8*1+0 kilometersPerHour|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 23 more
4|243|224A7C|Brake pressure|0:8s*100+-1000 kilopascal|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 22 more
4|243|224C2D|Steering wheel angle|0:16s*0.022+0 degrees|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 22 more
4|243|224C2F|Lateral acceleration|0:16s*0.001592796725+0 gravity|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 22 more
4|243|224C30|Longitudinal acceleration|0:16s*0.001592796725+0 gravity|OBDb/Buick-Envision, OBDb/Buick, OBDb/Cadillac-CT4 and 22 more
4|257|2228CB|Motor-generator A temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|258|22368F|Motor-generator B temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E1|221124|Brake pedal position circuit signal|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|221141|Ignition voltage|0:8*0.1+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|221942|AT output shaft speed; Transmission RPM|0:16s*0.25+0 rpm; 0:16*0.125+0 rpm|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|221C24|MG voltage 2|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|221C26|Motor inverter temperature sensor 1|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|221C28|Motor inverter temperature sensor 2|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|221C2A|Motor inverter temperature sensor 3|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|22207E|Ignition power mode|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2220D0|Ignition input on/off/start|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222411|State of charge raw 2; Battery pack state of charge raw LD 2|0:8*0.3921568627+0 scalar; 0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|222414|High voltage current|0:16s*0.05+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|222416|Battery temperature 2416|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|222417|Battery temperature 2417|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|222426|Regen braking axle torque request|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222429|High voltage volts|0:16s*0.015625+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E1|22242B|Regen braking axle torque predicted|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|22242C|Brake torque|0:16s*0.25+0 newtonMeters|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|222434|Axle torque driver requested|0:16*1+-22534 newtonMeters|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 5 more
4|7E1|222487|EV trip this drive cycle|0:16s*0.01+0 kilometers|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E1|22248C|Contactor open reason history 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|22248D|Contactor open reason history 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|22248E|Contactor open reason history 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|22248F|Contactor open reason history 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222490|Contactor open reason history 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222491|Contactor open reason history 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222492|Contactor open reason history 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222493|Contactor open reason history 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|22280D|Transmission fluid temperature, variant 8|0:8*1+-40 celsius|OBDb/Buick-Enclave, OBDb/Buick-Envision, OBDb/Buick and 15 more
4|7E1|222810|Throttle position calculated|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222862|Transmission pressure|0:16s*1+0 scalar|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 5 more
4|7E1|222881|Motor inverter active|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222883|Motor-generator A current|0:16s*0.1+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E1|222884|Motor-generator B current|0:16s*0.1+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E1|222885|Motor-generator A voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E1|222886|Motor-generator B voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E1|222889|Gear, AT position|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 7 more
4|7E1|22288A|Transmission torque requested|0:16*1+-22534 newtonMeters|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228CB|Motor temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228CD|Motor position sensor offset learn status|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228CF|Motor controller positive isolation voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228D0|Motor controller negative isolation voltage|0:16*0.01+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228DE|Motor phase U current|0:16s*0.04+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228E1|Motor phase V current|0:16s*0.04+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2228E4|Motor phase W current|0:16s*0.04+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|222C05|Transmission fluid pump, auxiliary|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C3|Internal mode switch 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C4|Internal mode switch 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C5|Internal mode switch 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C6|Internal mode switch 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C7|Internal mode switch 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C8|Internal mode switch 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233C9|Internal mode switch 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233CA|Internal mode switch 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233CB|Internal mode switch 9|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233CC|Internal mode switch 10|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2233CD|Internal mode switch 11|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236EE|One pedal disengage history 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236EF|One pedal disengage history 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F0|One pedal disengage history 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F1|One pedal disengage history 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F2|One pedal disengage history 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F3|One pedal disengage history 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F4|One pedal disengage history 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F5|One pedal disengage history 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F6|One pedal driving inhibit history 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F7|One pedal driving inhibit history 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F8|One pedal driving inhibit history 3|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236F9|One pedal driving inhibit history 4|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236FA|One pedal driving inhibit history 5|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236FB|One pedal driving inhibit history 6|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236FC|One pedal driving inhibit history 7|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E1|2236FD|One pedal driving inhibit history 8|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E3|221B1A|Shifter position indicator|0:8*1+-146 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B1B|Shifter X position sensor 1 duty cycle|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B1C|Shifter Y position sensor 1 duty cycle|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B1D|Shifter X position sensor 2 duty cycle|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B1E|Shifter Y position sensor 2 duty cycle|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B1F|Shifter X position sensor 1 frequency|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B20|Shifter Y position sensor 1 frequency|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B21|Shifter X position sensor 2 frequency|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B22|Shifter Y position sensor 2 frequency|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B23|Transmission park position switch 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B24|Transmission park position switch 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B25|Transmission shift interlock switch 1|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|221B26|Transmission shift interlock switch 2|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac-XT5, OBDb/Cadillac and 5 more
4|7E3|22280D|Transmission fluid temperature, variant 7|0:8*1+-40 celsius|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 10 more
4|7E4|2213AF|Cooling fan, radiator motor, commanded|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|221563|A/C low side pressure|0:8*1+0 kilopascal|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E4|221940|Transmission fluid temperature, variant 5|0:8*1+-40 celsius|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 8 more
4|7E4|221941|Transmission input shaft speed|0:8*1+0 rpm|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 8 more
4|7E4|221942|Output shaft speed|0:8*0.25+0 rpm|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 8 more
4|7E4|2219A1|Gear ratio|0:8*1+0 scalar|OBDb/Buick-Enclave, OBDb/Buick, OBDb/Cadillac-ELR and 8 more
4|7E4|221C43|Power electronics coolant temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|222414|Traction battery current|0:16s*0.05+0 amps|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 4 more
4|7E4|222429|Traction battery nominal voltage|0:16*0.015625+0 volts|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 4 more
4|7E4|22247A|Hood switch|0:8*0.01960784314+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2224AB|Charger system inactive time|0:16*2+0 seconds|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2224AC|Battery thermal conditioning inactive time|0:16*2+0 seconds|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2233E5|12V battery voltage|0:8*0.1+0 volts|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 4 more
4|7E4|2240E9|Battery pack resistance|0:16*0.5+0 ohms|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241A3|HV battery capacity; Battery pack capacity, raw|0:16*0.1+0 ampereHours; 0:16*0.1+0 ampereHours|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 5 more
4|7E4|2241A4|Battery coolant temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241A6|Electric range remaining|0:16*0.015625+0 kilometers|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E4|2241AF|Charger total power output available|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241B0|14V power available|0:16*0.0625+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241B1|Cabin A/C power, commanded|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241B2|Battery coolant pump speed; Cabin A/C power, measured|0:16s*1+0 rpm; 0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|2241B3|Cabin heater power, commanded|0:16s*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241B4|Heater - cabin|0:16s*1+0 watts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|2241B5|Battery heater power, commanded|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241B6|Battery heater power|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|2241B7|Charging limit ?|0:16s*1+0 watts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E4|2241C4|High voltage inverter voltage HD|0:16*0.025+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241DA|High voltage inverter voltage LD|0:16*0.52+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2241EC|High voltage actively tested vehicle isolation resistance|0:16*1+0 ohms|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22430E|Contactor commands|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224310|High voltage system interlock circuit|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224311|High voltage system interlock circuit status|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224329|MG voltage 6; Battery cell minimum voltage|0:16*0.0592111886+0 volts; 0:16*0.0006+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|22432A|Lowest voltage cell number|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22432B|Battery cell maximum voltage|0:16*0.0006+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22432C|Highest voltage cell number|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22432D|HV battery voltage; Battery pack voltage LD|0:16*0.52+0 volts; 0:16*0.52+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|22432F|Battery pack state of charge raw LD 3|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22433B|Battery pack minimum voltage|0:16*0.52+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22433C|Battery pack maximum voltage|0:16*0.52+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22433F|Battery pack minimum state of charge limit|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224349|Battery pack maximum temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22434A|Battery pack minimum temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22434B|Battery pack hottest module|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22434C|Battery pack coolest module|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22434F|HV battery temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|224356|High voltage current HD; High voltage current|0:16s*-0.1500150015+0 amps; 0:16s*-0.1498127341+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|224357|Electronics coolant pump, commanded|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224358|Electronics coolant pump speed|0:8*25+0 rpm|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224359|Battery coolant pump, commanded|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22435A|Battery coolant pump speed|0:8*25+0 rpm|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22435F|Battery pack state of charge variation|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224368|Charger AC voltage|0:8*2+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|224369|Charger AC current|0:8*0.2+0 amps|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|22436B|Charger HV voltage|0:16*0.5+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|22436C|Charger HV current|0:16s*0.05+0 amps|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|224372|Charger port door status|8:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224373|Charging mode|15:1*1+0|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|224375|Charger power output available|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224376|Charger power input available|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22437D|AC energy from the wall, last or current charge; Charger last charge AC energy|0:16*0.01+0 kilowattHours; 0:16*0.01+0 kilowattHours|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 5 more
4|7E4|22437F|Charger last charge HV energy output|0:16*0.01+0 kilowattHours|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224389|Lifetime charge energy|0:32*1+0 scalar|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E4|22439E|Battery heater duty; Battery heater, commanded|0:8*0.3921568627+0 percent; 0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|2243A5|HV battery charge count|0:16*1+0 scalar|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|2243A6|High voltage isolation test resistance|0:8*25+0 kiloohms|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2243AF|HV battery charge, raw|0:16*0.00152590219+0 percent|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|2243B0|Cabin heater coolant control solenoid valve command|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2243BB|Charger proximity detection circuit voltage|0:8*0.01960784314+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224416|Clock day of week|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224419|Motor control module positive supply isolation voltage|0:16*0.13+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22441A|Motor control module negative supply isolation voltage|0:16*0.13+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224423|Charger DC port positive isolation; Charger DC port negative isolation|0:8*2+0 volts; 8:8*2+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224424|Charger DC port current|0:16*0.0078125+-256 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224425|Charger DC port temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22442C|Battery pack coolant level switch|0:8*0.01960784314+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224445|Charger DC port current requested|0:16*0.0078125+-256 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22445D|Charger port lock actuator position signal|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22451E|Cabin blower motor speed request|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22451F|Cabin A/C compressor command|0:8*1+-1 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22452D|Charger AC input status duty cycle|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|22452E|Charger DC output status duty cycle|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224531|Charging level|0:8*1+0|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|224533|Charger AC current requested|0:8*0.3+0 amps|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224545|Charger AC control pilot voltage|0:8*0.05+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224546|Charger AC control pilot|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224558|Charger system HV interlock circuit|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224559|Charger system HV interlock circuit status|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224564|Charger system efficiency, active test status|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224565|Charger system efficiency, active test|0:8*0.78125+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|224566|Charger system efficiency, passive test|0:8*0.7843137255+0 percent|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2245F9|Battery pack capacity, raw|0:16*0.01+0 ampereHours|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2245FF|HV battery capacity, 2019|0:16*0.01+0 ampereHours|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E4|22801E|Air temperature 1|0:8*0.5+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 7 more
4|7E4|22801F|Air temperature 2|0:8*0.5+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|2282B2|Vent temperature; Cabin A/C low side sensor pressure|0:8*0.125+-10 celsius; 0:8*2.7294+0 kilopascal|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E4|2282B3|Cabin A/C low side sensor voltage|0:8*0.02+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2282B4|Cabin A/C compressor speed commanded|0:16*1+0 rpm|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2282B5|Cabin A/C compressor speed|0:16*1+0 rpm|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|2282B7|Cabin A/C compressor power consumption|0:16*1+0 watts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E4|228334|HV battery charge|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E4|22905C|Hood position|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E6|224501|Brake pedal position 1|0:16s*0.01+0 millimeters|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E6|224502|Brake pedal position 2|0:16s*0.01+0 millimeters|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E6|224509|Brake motor driver temperature 1|0:8s*1+0 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E6|22450A|Brake motor driver temperature 2|0:8s*1+0 celsius|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E7|2227C6|State of charge, high resolution|0:16*0.00152590219+0 percent|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 4 more
4|7E7|222AF5|Cell voltage, average; Cell voltage, minimum; Cell voltage, maximum|0:16*0.0001+0 volts; 16:16*0.0001+0 volts; 32:16*0.0001+0 volts|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 4 more
4|7E7|222B43|State of charge|0:8*0.3921568627+0 percent|OBDb/Buick, OBDb/Cadillac-LYRIQ, OBDb/Cadillac and 4 more
4|7E7|2240D3|Battery controller 5V reference voltage; Battery 5V reference voltage|0:16s*7.629394531e-05+5 volts; 0:16s*7.629510948e-05+5 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240D4|HV battery current; Battery pack current HD|0:16s*-0.05+0 amps; 0:16s*0.05+0 amps|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240D7|Battery section 1 temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240D9|Battery section 2 temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240DB|Battery section 3 temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240DD|Battery section 4 temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240DF|Battery section 5 temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|2240E1|Battery section 6 temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
4|7E7|224181|HV battery module 01 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224182|HV battery module 02 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224183|HV battery module 03 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224184|HV battery module 04 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224185|HV battery module 05 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224186|HV battery module 06 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224187|HV battery module 07 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224188|HV battery module 08 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224189|HV battery module 09 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22418A|HV battery module 10 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22418B|HV battery module 11 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22418C|HV battery module 12 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22418D|HV battery module 13 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22418E|HV battery module 14 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22418F|HV battery module 15 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224190|HV battery module 16 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224191|HV battery module 17 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224192|HV battery module 18 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224193|HV battery module 19 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224194|HV battery module 20 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224195|HV battery module 21 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224196|HV battery module 22 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224197|HV battery module 23 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224198|HV battery module 24 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224199|HV battery module 25 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22419A|HV battery module 26 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22419B|HV battery module 27 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22419C|HV battery module 28 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22419D|HV battery module 29 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22419E|HV battery module 30 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22419F|HV battery module 31 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|2241A4|Battery coolant temperature|0:8*1+-40 celsius|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 4 more
4|7E7|224200|HV battery module 32 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224201|HV battery module 33 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224202|HV battery module 34 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224203|HV battery module 35 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224204|HV battery module 36 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224205|HV battery module 37 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224206|HV battery module 38 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224207|HV battery module 39 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224208|HV battery module 40 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224209|HV battery module 41 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22420A|HV battery module 42 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22420B|HV battery module 43 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22420C|HV battery module 44 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22420D|HV battery module 45 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22420E|HV battery module 46 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22420F|HV battery module 47 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224210|HV battery module 48 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224211|HV battery module 49 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224212|HV battery module 50 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224213|HV battery module 51 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224214|HV battery module 52 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224215|HV battery module 53 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224216|HV battery module 54 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224217|HV battery module 55 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224218|HV battery module 56 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224219|HV battery module 57 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22421A|HV battery module 58 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22421B|HV battery module 59 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22421C|HV battery module 60 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22421D|HV battery module 61 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22421E|HV battery module 62 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22421F|HV battery module 63 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224220|HV battery module 64 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224221|HV battery module 65 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224222|HV battery module 66 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224223|HV battery module 67 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224224|HV battery module 68 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224225|HV battery module 69 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224226|HV battery module 70 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224227|HV battery module 71 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224228|HV battery module 72 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224229|HV battery module 73 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22422A|HV battery module 74 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22422B|HV battery module 75 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22422C|HV battery module 76 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22422D|HV battery module 77 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22422E|HV battery module 78 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22422F|HV battery module 79 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224230|HV battery module 80 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224231|HV battery module 81 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224232|HV battery module 82 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224233|HV battery module 83 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224234|HV battery module 84 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224235|HV battery module 85 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224236|HV battery module 86 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224237|HV battery module 87 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224238|HV battery module 88 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224239|HV battery module 89 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22423A|HV battery module 90 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22423B|HV battery module 91 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22423C|HV battery module 92 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22423D|HV battery module 93 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22423E|HV battery module 94 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|22423F|HV battery module 95 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|224240|HV battery module 96 voltage|0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-CT6, OBDb/Cadillac-ELR and 7 more
4|7E7|2244B9|Battery cell average voltage 2|0:16*0.000125+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E7|228002|Ignition power mode, battery energy control module|0:8*1+0 scalar|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E7|2282A3|Battery pack terminal voltage LD|0:8*2+0 volts|OBDb/Buick, OBDb/Cadillac, OBDb/Chevrolet-Bolt-EUV and 4 more
4|7E7|22C218|Battery average cell voltage; Battery cell average voltage|0:16*7.629394531e-05+0 volts; 0:16*7.629510948e-05+0 volts|OBDb/Buick, OBDb/Cadillac-ELR, OBDb/Cadillac and 6 more
5|7E0|1A6D|Oil life alternate service 1A|eq B3*100/256|gm-c1xx-wican
5|7E0|2102|Barometric Pressure|eq H/255*119 kPa|alm4096 Holden
5|7E0|2103|Desired Ignition timing|eq (G-64)/2.677 deg|alm4096 Holden
5|7E0|2104|Voltage O2 Sensor2|eq (G*256+F)*4.88 mV|alm4096 Holden
5|7E0|2106|Signal Throtle Position|eq C/255*100 %|alm4096 Holden
5|7E0|210B|FL Wheel Speed|eq AA km/h|alm4096 Holden
5|7E0|210D|Desired Idle|eq M*256+N rpm|alm4096 Holden
5|7E0|2117|Time from the start engine|eq (I*256+J)/10 sec|alm4096 Holden
5|7E0|220021|Distance with check engine light on|eq A*256+B km|gmtnation, obd-discover Silverado HD
5|7E0|22004C|Commanded Throttle Pos|eq A*100/255 %|alm4096 Holden, obd-discover Silverado HD
5|7E0|220178|Ethanol Content (GM)|eq A*100/255 %|noddy VE Calais
5|7E0|221100|A/C, fan and range status bits|eq bits|gmtnation, AngryCaffeine Cavalier
5|7E0|221101|Shift solenoid bits|eq bits|gmtnation
5|7E0|221102|~Engine Oil Pressure Switch (bit 2) (4.2l)|eq Lookup(Bit(A:2)::0='OK':1='LOW') PSI|AngryCaffeine Cavalier
5|7E0|221103|A/C and fan status bits|eq bits|gmtnation
5|7E0|221106|Throttle fuel disable|eq bit 0|gmtnation
5|7E0|221107|Throttle at idle, ignition state|eq bits|gmtnation
5|7E0|221110|A/C relay command|eq bit 2|gmtnation, AngryCaffeine Cavalier
5|7E0|221112|O2 heaters|eq bits 1, 2|gmtnation, AngryCaffeine Cavalier
5|7E0|221113|Transmission selector|eq bits|gmtnation
5|7E0|221116|~Cruise Set/Decel Button (bit 5)|eq Lookup(Bit(A:5)::0='OFF':1='ON')|AngryCaffeine Cavalier
5|7E0|221117|(no name published)||obd2-dash
5|7E0|221120|Loop status, power enrichment|eq bits 0, 7|gmtnation, AngryCaffeine Cavalier
5|7E0|221121|~TCC Enable (bit 5)|eq BIT(A:5) Bit|AngryCaffeine Cavalier
5|7E0|221122|~TCC Control (bit 6)|eq Bit(A:6) Bit|AngryCaffeine Cavalier
5|7E0|221142|MAP sensor|eq (A/51+0.2111)*39.2156|gmtnation, AngryCaffeine Cavalier
5|7E0|221146|O2 sensor voltage|eq A/256/0.9 V|gmtnation, AngryCaffeine Cavalier
5|7E0|22114C|(no name published)||obd2-dash
5|7E0|22114D|~Gen F Terminal Signal %|eq A/2.55 Percent|AngryCaffeine Cavalier, GMT800 ScanGauge
5|7E0|22114E|Fuel tank pressure sensor|eq A/51 V|gmtnation, AngryCaffeine Cavalier
5|7E0|221155|Fuel level sensor|eq A/51 V|gmtnation, AngryCaffeine Cavalier, gm-c1xx-wican
5|7E0|22115D|~CKP Active Counter|eq A Counter|AngryCaffeine Cavalier
5|7E0|22115E|Camshaft position sensor|eq A|gmtnation, AngryCaffeine Cavalier
5|7E0|22115F|~CMP or Med Res Resynch Count #1|eq A Count|AngryCaffeine Cavalier
5|7E0|221160|~CMP or Med Res Resynch Count #2|eq A Count|AngryCaffeine Cavalier
5|7E0|221177|Ethanol (uncertain)||gmtnation
5|7E0|221191|Torque Converter Clutch Slip|eq (S_A*256+B)/8 RPM|alm4096 Holden
5|7E0|22119A|Injector Pulse Width (Cyl 8)|eq (((A<8)+B)/65.535) ms|Torque GM set, alm4096 Holden, obd2-dash
5|7E0|2211A3|~TWC Temperature Calculated|eq A*10 °F|AngryCaffeine Cavalier
5|7E0|2211A4|~A/C High Pressure #2|eq A*1.83-14.7 PSI|AngryCaffeine Cavalier
5|7E0|2211AC|Calculated air flow|eq (A*256+B)/128|gmtnation, AngryCaffeine Cavalier, gm-c1xx-wican
5|7E0|2211AE|Spark Advance|eq (A+20)/0.35 Deg.|Torque GM set, noddy VE Calais
5|7E0|2211AF|O2 sensor 1 crossover counts|eq A|gmtnation
5|7E0|2211B0|O2 sensor 2 crossover counts|eq A|gmtnation
5|7E0|2211BB|EGR closed position|eq A/51 V|gmtnation
5|7E0|2211BD|EGR test counts|eq A|gmtnation
5|7E0|2211C1|EGR position error|eq A/2.55 %|gmtnation
5|7E0|2211CA|O2 sensor B1S1 warm-up time|eq A s|gmtnation
5|7E0|2211CB|O2 sensor B1S2 warm-up time|eq A s|gmtnation
5|7E0|2211CC|O2 sensor 3 warm-up time|eq A s|gmtnation
5|7E0|2211EE|Misfires now, cylinder 9|eq A|gmtnation, Torque GM set
5|7E0|2211EF|Misfires now, cylinder 10|eq A|gmtnation, Torque GM set
5|7E0|2211F0|Misfires now, cylinder 11|eq A|gmtnation, Torque GM set
5|7E0|2211F1|Misfires now, cylinder 12|eq A|gmtnation, Torque GM set
5|7E0|2211FC|Misfire Cyl.9 History|eq (A<8)+B Count|Torque GM set
5|7E0|2211FD|Misfire Cyl.10 History|eq (A<8)+B Count|Torque GM set
5|7E0|2211FE|Misfire Cyl.11 History|eq (A<8)+B Count|Torque GM set
5|7E0|2211FF|Misfire Cyl.12 History|eq (A<8)+B Count|Torque GM set
5|7E0|22120D|~Fuel Trim Index|eq (A-127.5)/1.275|AngryCaffeine Cavalier
5|7E0|22121E|Odometer||gmtnation, Torque GM set
5|7E0|22122A|Misfire data cycles|eq A|gmtnation, obd-discover Silverado HD
5|7E0|221250|MAF frequency|eq A*256+B Hz|gmtnation
5|7E0|2212B0|Seen in logs, unnamed||gmtnation, obd-discover Silverado HD
5|7E0|2212B4|Accelerator pedal position|eq A %|gmtnation, gm-c1xx-wican, obd-discover Silverado HD
5|7E0|2212B7|~TPS Sensor #1 %|eq A Percent|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E0|2212B8|~TPS Sensor #2 %|eq A Percent|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E0|2212B9|~TPS Sensor #2 Volts|eq (A/255)*5 Volts|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E0|2212BA|~TPS Sensor #1 Volts|eq (A/255)*5 Volts|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E0|2212C5|Fuel tank level|eq A/2.55 %|gmtnation, GMT800 ScanGauge
5|7E0|2212E2|Seen in logs, unnamed||gmtnation
5|7E0|2212E3|Seen in logs, unnamed||gmtnation
5|7E0|2212F6|Knock sensor 1||gmtnation
5|7E0|221315|Cruise control event history 1||gmtnation, obd-discover Silverado HD
5|7E0|221316|Cruise control event history 2||gmtnation, obd-discover Silverado HD
5|7E0|221317|Cruise control event history 3||gmtnation, obd-discover Silverado HD
5|7E0|221318|Cruise control event history 4||gmtnation, obd-discover Silverado HD
5|7E0|221319|Cruise control event history 5||gmtnation, obd-discover Silverado HD
5|7E0|22131A|Cruise control event history 6||gmtnation, obd-discover Silverado HD
5|7E0|22131B|Cruise control event history 7||gmtnation, obd-discover Silverado HD
5|7E0|22131C|Cruise control event history 8||gmtnation, obd-discover Silverado HD
5|7E0|22131D|Fuel tank capacity|eq (A*256+B)/64 L|gmtnation, obd-discover Silverado HD
5|7E0|22131E|RPM|eq A*256+B|gmtnation, obd-discover Silverado HD
5|7E0|22132A|Fuel remaining|eq (A*256+B)/64 L|gmtnation, GMT800 ScanGauge, obd-discover Silverado HD
5|7E0|221338|Rear tank sensor voltage||gmtnation, obd-discover Silverado HD
5|7E0|22147A|Knock sensor 2||gmtnation
5|7E0|22151C|AIR pressure|eq A/255*110+40 kPa|gmtnation
5|7E0|221540|(no name published)||obd2-dash
5|7E0|221542|(no name published)||obd2-dash
5|7E0|221543|(no name published)||obd2-dash
5|7E0|221549|AIR voltage|eq A/51 V|gmtnation
5|7E0|221570|*M Short Term Fuel Trip Bank1|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E0|221571|*M Short Term Fuel Trip Bank2|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E0|221572|*M Long Term Fuel Trip Bank1|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E0|221573|*M Long Term Fuel Trip Bank 2|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E0|221603|Transmission Temp (Not Fluid)|eq (A-40)*1.333333 °C|Torque GM set
5|7E0|22160D|Startup coolant temperature|eq A|gmtnation
5|7E0|221617|Desired idle airflow||gmtnation
5|7E0|22162B|Fan speed|eq A*16 rpm|gmtnation
5|7E0|22163D|Desired Fuel Pressure|eq ((A*145/10)/100)kPsi|alm4096 Holden, obd2-dash
5|7E0|22163E|Actual Fuel Pressure|eq ((A*145/10)/100)kPSI|alm4096 Holden, obd2-dash
5|7E0|22163F|Desired fan speed||gmtnation
5|7E0|221641|Fan duty cycle (uncertain)|eq A/2.55 %|gmtnation
5|7E0|22165E|(no name published)||sierra-auto
5|7E0|2217AC|Transmission gear (guess)||sierra-auto
5|7E0|221904|Transmission pressure switch position||gmtnation
5|7E0|221920|Transmission select|eq bits|gmtnation, AngryCaffeine Cavalier
5|7E0|221921|Transmission range|eq bits|gmtnation
5|7E0|221941|Seen in logs, input shaft speed||gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E0|221942|Transmission Output Speed|eq ((A<8)+B)*.125 RPM|Torque GM set, AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E0|221949|Transmission Fluid Temp (GM Method 3)|eq (A-40)/0.75 °C|Torque GM set, gm-c1xx-wican, sierra-auto
5|7E0|22194C|Gear selector position||gmtnation, obd-discover Silverado HD
5|7E0|221951|Transmission range or pressure switch|eq bits|gmtnation, AngryCaffeine Cavalier, gm-c1xx-wican and 1 more
5|7E0|221954|A/C clutch request|eq bit 4|gmtnation, AngryCaffeine Cavalier
5|7E0|221970|Lockup apply solenoid||gmtnation
5|7E0|221973|Tow/haul mode|eq bit 0|gmtnation
5|7E0|22197E|Tap shift buttons|eq bits 2, 3|gmtnation, obd-discover Silverado HD
5|7E0|221990|Transmission Oil Life|eq (A/255)*100 %|Torque GM set
5|7E0|221996|Last shift error|eq A/40 s|gmtnation
5|7E0|22199B|Current TAP cell||gmtnation
5|7E0|22199C|Unnamed on the forum||gmtnation
5|7E0|221AD0|Transmission Overall Efficiency|eq A/2.55 %|Torque GM set
5|7E0|221AE9|Torque Converter Efficiency|eq A/2.55 %|Torque GM set, noddy VE Calais
5|7E0|221C26|(no name published)||VoltTracker
5|7E0|221C28|(no name published)||VoltTracker
5|7E0|221C2A|(no name published)||VoltTracker
5|7E0|222101|~Key in Ignition|eq Lookup(Bit(A:0)::0='NO':1='YES') Bit Lookup|AngryCaffeine Cavalier
5|7E0|22210F|Rear window state||gmtnation
5|7E0|222121|Steering wheel sensor|eq A/51 V|gmtnation
5|7E0|222124|Seen in logs, unnamed||gmtnation
5|7E0|222211|Knock Retard (Total)|eq A-128 °|noddy VE Calais
5|7E0|22221C|Seen in logs, unnamed||gmtnation
5|7E0|222414|(no name published)||VoltTracker
5|7E0|222429|(no name published)||VoltTracker
5|7E0|22242C|(no name published)||VoltTracker
5|7E0|222487|(no name published)||VoltTracker
5|7E0|2224B0|(no name published)||VoltTracker
5|7E0|222862|Transmission Oil Pressure|eq (S_A*256+B)|alm4096 Holden
5|7E0|222889|PRNDL|eq (A)|alm4096 Holden, VoltTracker
5|7E0|2228CB|(no name published)||VoltTracker
5|7E0|223C08|Transfer case computer part number||gmtnation
5|7E0|223C0A|Transfer case computer operating system||gmtnation
5|7E0|223C0C|Transfer case computer calibration||gmtnation
5|7E0|224051|ABS F/R L/R Wheel Speed|eq (A) km/hr|alm4096 Holden, VoltTracker
5|7E0|224054|(no name published)||VoltTracker
5|7E0|2240D4|(no name published)||VoltTracker
5|7E0|2240D7|(no name published)||VoltTracker
5|7E0|2240D9|(no name published)||VoltTracker
5|7E0|2240DB|(no name published)||VoltTracker
5|7E0|2240DD|(no name published)||VoltTracker
5|7E0|2240DF|(no name published)||VoltTracker
5|7E0|2240E1|(no name published)||VoltTracker
5|7E0|2240E9|(no name published)||VoltTracker
5|7E0|224106|Door lock status|eq bit 2|gmtnation, obd-discover Silverado HD
5|7E0|224181|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22419F|(no name published)||VoltTracker
5|7E0|2241A3|(no name published)||VoltTracker
5|7E0|2241A4|(no name published)||VoltTracker
5|7E0|2241B0|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|2241B1|(no name published)||VoltTracker
5|7E0|2241B2|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|2241B3|(no name published)||VoltTracker
5|7E0|2241B4|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|2241B5|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|2241B6|(no name published)||VoltTracker
5|7E0|2241E0|(no name published)||VoltTracker
5|7E0|2241EC|(no name published)||VoltTracker
5|7E0|224200|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|224240|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|224329|(no name published)||VoltTracker
5|7E0|22432A|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22432B|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22432C|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22433B|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22433C|(no name published)||VoltTracker
5|7E0|22433F|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|224349|(no name published)||VoltTracker
5|7E0|22434A|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22434B|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22434C|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22434F|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22435A|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22435F|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|22437E|(no name published)||VoltTracker
5|7E0|2243A6|(no name published)||VoltTracker
5|7E0|2243AF|(no name published)||VoltTracker
5|7E0|224501|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|224502|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E0|2245F9|(no name published)||VoltTracker
5|7E0|22801E|Outside Temp Filtered|eq (((A-40)/8))C|alm4096 Holden
5|7E0|2282B5|(no name published)||VoltTracker
5|7E0|2282B7|(no name published)||VoltTracker
5|7E0|228334|(no name published)||VoltTracker
5|7E0|22C218|(no name published)||VoltTracker
5|7E0|22C901|(no name published)||VoltTracker
5|7E0|22FC30|Flex fuel spark (uncertain)||gmtnation
5|7E2|220005|Engine Coolant Temp|eq (A-40)*C|alm4096 Holden, obd-gauge-cluster, obd-discover Silverado HD
5|7E2|22000D|Speed|eq (A)km/h|alm4096 Holden, obd-discover Silverado HD
5|7E2|22000E|*M Spark Advance|eq (A/2-64)Deg|alm4096 Holden, obd-discover Silverado HD
5|7E2|22000F|*M Intake Air Temp IAT|eq ((A-40)/2)C|alm4096 Holden, obd-discover Silverado HD
5|7E2|220014|O2 sensor B1S1 (same scaling as standard 14)||gmtnation, obd-discover Silverado HD
5|7E2|220015|O2 sensor B1S2 (same scaling as standard 15)||gmtnation, obd-discover Silverado HD
5|7E2|22001F|Trans Line Pressure|eq (A*256)+B kPa|noddy VE Calais, obd-discover Silverado HD
5|7E2|220021|Distance with check engine light on|eq A*256+B km|gmtnation, obd-discover Silverado HD
5|7E2|22002F|Fuel level|eq A/2.55 %|gmtnation, alm4096 Holden, obd-discover Silverado HD
5|7E2|220042|Control Module Voltage|eq ((A*256+B)/1000)V|alm4096 Holden, VoltTracker, obd-discover Silverado HD
5|7E2|22004C|*M Commanded Throttle Pos|eq (A*100/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E2|220052|Ethanol (tried on the forum)||gmtnation, obd-discover Silverado HD
5|7E2|221100|A/C, fan and range status bits|eq bits|gmtnation, AngryCaffeine Cavalier
5|7E2|221101|Shift solenoid bits|eq bits|gmtnation
5|7E2|221102|~Engine Oil Pressure Switch (bit 2) (4.2l)|eq Lookup(Bit(A:2)::0='OK':1='LOW') PSI|AngryCaffeine Cavalier
5|7E2|221103|A/C and fan status bits|eq bits|gmtnation
5|7E2|221106|Throttle fuel disable|eq bit 0|gmtnation
5|7E2|221107|Throttle at idle, ignition state|eq bits|gmtnation
5|7E2|221110|A/C relay command|eq bit 2|gmtnation, AngryCaffeine Cavalier
5|7E2|221112|O2 heaters|eq bits 1, 2|gmtnation, AngryCaffeine Cavalier
5|7E2|221113|Transmission selector|eq bits|gmtnation
5|7E2|221116|~Cruise Set/Decel Button (bit 5)|eq Lookup(Bit(A:5)::0='OFF':1='ON')|AngryCaffeine Cavalier
5|7E2|221117|(no name published)||obd2-dash
5|7E2|221120|Loop status, power enrichment|eq bits 0, 7|gmtnation, AngryCaffeine Cavalier
5|7E2|221121|~TCC Enable (bit 5)|eq BIT(A:5) Bit|AngryCaffeine Cavalier
5|7E2|221122|~TCC Control (bit 6)|eq Bit(A:6) Bit|AngryCaffeine Cavalier
5|7E2|221131|Fuel or crank status bits|eq bits|gmtnation, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221142|MAP sensor|eq (A/51+0.2111)*39.2156|gmtnation, AngryCaffeine Cavalier
5|7E2|221144|A/C high side pressure|eq A*1.83-14.7 psi|gmtnation, AngryCaffeine Cavalier, GMT800 ScanGauge
5|7E2|221145|O2 sensor voltage|eq A/256/0.9 V|gmtnation, Torque GM set, AngryCaffeine Cavalier and 1 more
5|7E2|221146|O2 sensor voltage|eq A/256/0.9 V|gmtnation, AngryCaffeine Cavalier
5|7E2|22114B|EGR analog input||gmtnation, Torque GM set, AngryCaffeine Cavalier
5|7E2|22114C|(no name published)||obd2-dash
5|7E2|22114D|~Gen F Terminal Signal %|eq A/2.55 Percent|AngryCaffeine Cavalier, GMT800 ScanGauge
5|7E2|22114E|Fuel tank pressure sensor|eq A/51 V|gmtnation, AngryCaffeine Cavalier
5|7E2|221154|Engine oil temperature|eq A-40 °C|gmtnation, Torque GM set, alm4096 Holden and 3 more
5|7E2|221155|Fuel level sensor|eq A/51 V|gmtnation, AngryCaffeine Cavalier
5|7E2|22115C|Engine oil pressure|eq A*0.58-14.7 psi|gmtnation, Torque GM set, noddy VE Calais and 2 more
5|7E2|22115D|~CKP Active Counter|eq A Counter|AngryCaffeine Cavalier
5|7E2|22115E|Camshaft position sensor|eq A|gmtnation, AngryCaffeine Cavalier
5|7E2|22115F|~CMP or Med Res Resynch Count #1|eq A Count|AngryCaffeine Cavalier
5|7E2|221160|~CMP or Med Res Resynch Count #2|eq A Count|AngryCaffeine Cavalier
5|7E2|221161|Outside air temperature|eq A-40 °F|Torque GM set, alm4096 Holden
5|7E2|221170|Evap|eq A / 2.55 %|Torque GM set, AngryCaffeine Cavalier, obd2-dash
5|7E2|221171|EGR Duty Cycle|eq A / 2.55 %|Torque GM set, AngryCaffeine Cavalier, obd2-dash
5|7E2|221172|Idle air control position||gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|221177|Ethanol (uncertain)||gmtnation
5|7E2|221190|Fuel trim cell|eq A|gmtnation, AngryCaffeine Cavalier
5|7E2|221191|Torque Converter Clutch Slip|eq (S_A*256+B)/8 RPM|alm4096 Holden
5|7E2|221192|Desired idle speed|eq (A*256+B)/4 rpm|gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|221193|Injector Pulse Width (Cyl 1)|eq (((A<8)+B)/65.535) ms|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221194|Injector Pulse Width (Cyl 2)|eq (((A<8)+B)/65.535) ms|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221195|Injector Pulse Width (Cyl 3)|eq (((A<8)+B)/65.535) ms|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221196|Injector Pulse Width (Cyl 4)|eq (((A<8)+B)/65.535) ms|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221197|Injector Pulse Width (Cyl 5)|eq (((A<8)+B)/65.535) ms|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|221198|Injector Pulse Width (Cyl 6)|eq (((A<8)+B)/65.535) ms|Torque GM set, noddy VE Calais, alm4096 Holden and 1 more
5|7E2|221199|Injector Pulse Width (Cyl 7)|eq (((A<8)+B)/65.535) ms|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|22119A|Injector Pulse Width (Cyl 8)|eq (((A<8)+B)/65.535) ms|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|22119D|~Barometer|eq (A/51)*2.74+1.5 PSI|AngryCaffeine Cavalier, alm4096 Holden, obd2-dash
5|7E2|22119E|Desired air-fuel ratio|eq A/10|gmtnation, Torque GM set, AngryCaffeine Cavalier and 1 more
5|7E2|22119F|Oil Life (Engine)|eq (A/255)*100 %|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 2 more
5|7E2|2211A1|Engine run time|eq (A*256+B)/60 min|gmtnation, AngryCaffeine Cavalier, alm4096 Holden
5|7E2|2211A3|~TWC Temperature Calculated|eq A*10 °F|AngryCaffeine Cavalier
5|7E2|2211A4|~A/C High Pressure #2|eq A*1.83-14.7 PSI|AngryCaffeine Cavalier
5|7E2|2211A6|Knock retard|eq A*22.5/256 °|gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|2211AC|Calculated air flow|eq (A*256+B)/128|gmtnation, AngryCaffeine Cavalier
5|7E2|2211AE|Spark Advance|eq (A+20)/0.35 Deg.|Torque GM set, noddy VE Calais
5|7E2|2211AF|O2 sensor 1 crossover counts|eq A|gmtnation
5|7E2|2211B0|O2 sensor 2 crossover counts|eq A|gmtnation
5|7E2|2211BB|EGR closed position|eq A/51 V|gmtnation
5|7E2|2211BD|EGR test counts|eq A|gmtnation
5|7E2|2211C1|EGR position error|eq A/2.55 %|gmtnation
5|7E2|2211CA|O2 sensor B1S1 warm-up time|eq A s|gmtnation
5|7E2|2211CB|O2 sensor B1S2 warm-up time|eq A s|gmtnation
5|7E2|2211CC|O2 sensor 3 warm-up time|eq A s|gmtnation
5|7E2|2211EA|Misfires now, cylinder 5|eq A|gmtnation, Torque GM set, noddy VE Calais and 1 more
5|7E2|2211EB|Misfires now, cylinder 6|eq A|gmtnation, Torque GM set, noddy VE Calais and 1 more
5|7E2|2211EC|Misfires now, cylinder 7|eq A|gmtnation, Torque GM set, noddy VE Calais and 1 more
5|7E2|2211ED|Misfires now, cylinder 8|eq A|gmtnation, Torque GM set, noddy VE Calais and 1 more
5|7E2|2211EE|Misfires now, cylinder 9|eq A|gmtnation, Torque GM set
5|7E2|2211EF|Misfires now, cylinder 10|eq A|gmtnation, Torque GM set
5|7E2|2211F0|Misfires now, cylinder 11|eq A|gmtnation, Torque GM set
5|7E2|2211F1|Misfires now, cylinder 12|eq A|gmtnation, Torque GM set
5|7E2|2211F8|Misfire history, cylinder 5|eq A*256+B|gmtnation, Torque GM set, alm4096 Holden
5|7E2|2211F9|Misfire history, cylinder 6|eq A*256+B|gmtnation, Torque GM set, alm4096 Holden
5|7E2|2211FA|Misfire Cyl.7 History|eq (A<8)+B Count|Torque GM set, alm4096 Holden
5|7E2|2211FB|Misfire Cyl.8 History|eq (A<8)+B Count|Torque GM set, alm4096 Holden
5|7E2|2211FC|Misfire Cyl.9 History|eq (A<8)+B Count|Torque GM set
5|7E2|2211FD|Misfire Cyl.10 History|eq (A<8)+B Count|Torque GM set
5|7E2|2211FE|Misfire Cyl.11 History|eq (A<8)+B Count|Torque GM set
5|7E2|2211FF|Misfire Cyl.12 History|eq (A<8)+B Count|Torque GM set
5|7E2|221200|Current misfires, all cylinders|eq A|gmtnation, AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E2|221201|Misfire history, cylinder 1|eq A*256+B|gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|221202|Misfire history, cylinder 2|eq A*256+B|gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|221203|Misfire history, cylinder 3|eq A*256+B|gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|221204|Misfire history, cylinder 4|eq A*256+B|gmtnation, Torque GM set, AngryCaffeine Cavalier and 2 more
5|7E2|221205|Misfires now, cylinder 2 (1 and 2 swapped)|eq A|gmtnation, Torque GM set, AngryCaffeine Cavalier and 3 more
5|7E2|221206|Misfires now, cylinder 1|eq A|gmtnation, Torque GM set, AngryCaffeine Cavalier and 3 more
5|7E2|221207|Misfires now, cylinder 3|eq A|gmtnation, Torque GM set, AngryCaffeine Cavalier and 3 more
5|7E2|221208|Misfires now, cylinder 4|eq A|gmtnation, Torque GM set, AngryCaffeine Cavalier and 3 more
5|7E2|22120D|~Fuel Trim Index|eq (A-127.5)/1.275|AngryCaffeine Cavalier
5|7E2|22121E|Odometer||gmtnation, Torque GM set
5|7E2|22122A|Misfire data cycles|eq A|gmtnation, obd-discover Silverado HD
5|7E2|221250|MAF frequency|eq A*256+B Hz|gmtnation
5|7E2|221251|Barometric pressure|eq A kPa|gmtnation, alm4096 Holden, obd2-dash
5|7E2|22125D|Knock retard, alternative|eq A*22.5/256 °|gmtnation, Torque GM set, alm4096 Holden
5|7E2|22125E|Knock sensor active counter|eq A Count|Torque GM set, alm4096 Holden
5|7E2|2212B0|Seen in logs, unnamed||gmtnation, obd-discover Silverado HD
5|7E2|2212B1|Seen in logs, unnamed||gmtnation, obd-discover Silverado HD
5|7E2|2212B4|Accelerator pedal position|eq A %|gmtnation, obd-discover Silverado HD
5|7E2|2212B7|~TPS Sensor #1 %|eq A Percent|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E2|2212B8|~TPS Sensor #2 %|eq A Percent|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E2|2212B9|~TPS Sensor #2 Volts|eq (A/255)*5 Volts|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E2|2212BA|~TPS Sensor #1 Volts|eq (A/255)*5 Volts|AngryCaffeine Cavalier, obd-discover Silverado HD
5|7E2|2212C3|Injector PWM Bank 1|eq ((A*256)+B)/66.56 ms|Torque GM set, noddy VE Calais, RealDash GM LS and 1 more
5|7E2|2212C4|Injector PWM Bank 2|eq ((A*256)+B)/66.56 ms|Torque GM set, noddy VE Calais, RealDash GM LS and 1 more
5|7E2|2212C5|Fuel tank level|eq A/2.55 %|gmtnation, GMT800 ScanGauge
5|7E2|2212E2|Seen in logs, unnamed||gmtnation
5|7E2|2212E3|Seen in logs, unnamed||gmtnation
5|7E2|2212F6|Knock sensor 1||gmtnation
5|7E2|221315|Cruise control event history 1||gmtnation, obd-discover Silverado HD
5|7E2|221316|Cruise control event history 2||gmtnation, obd-discover Silverado HD
5|7E2|221317|Cruise control event history 3||gmtnation, obd-discover Silverado HD
5|7E2|221318|Cruise control event history 4||gmtnation, obd-discover Silverado HD
5|7E2|221319|Cruise control event history 5||gmtnation, obd-discover Silverado HD
5|7E2|22131A|Cruise control event history 6||gmtnation, obd-discover Silverado HD
5|7E2|22131B|Cruise control event history 7||gmtnation, obd-discover Silverado HD
5|7E2|22131C|Cruise control event history 8||gmtnation, obd-discover Silverado HD
5|7E2|22131D|Fuel tank capacity|eq (A*256+B)/64 L|gmtnation, obd-discover Silverado HD
5|7E2|22131E|RPM|eq A*256+B|gmtnation, obd-discover Silverado HD
5|7E2|22132A|Fuel remaining|eq (A*256+B)/64 L|gmtnation, GMT800 ScanGauge, obd-discover Silverado HD
5|7E2|221338|Rear tank sensor voltage||gmtnation, obd-discover Silverado HD
5|7E2|221470|Engine oil pressure|eq A*0.578 psi|gmtnation, Torque GM set, noddy VE Calais and 5 more
5|7E2|22147A|Knock sensor 2||gmtnation
5|7E2|22151C|AIR pressure|eq A/255*110+40 kPa|gmtnation
5|7E2|221538|Inlet air temp2 (IAT2)|eq A-40 °C|Torque GM set, alm4096 Holden
5|7E2|221540|(no name published)||obd2-dash
5|7E2|221542|(no name published)||obd2-dash
5|7E2|221543|(no name published)||obd2-dash
5|7E2|221549|AIR voltage|eq A/51 V|gmtnation
5|7E2|221564|AirCon High Side Pressure|eq A*2.02 psi|Torque GM set, alm4096 Holden, obd-discover Silverado HD
5|7E2|221570|*M Short Term Fuel Trip Bank1|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E2|221571|*M Short Term Fuel Trip Bank2|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E2|221572|*M Long Term Fuel Trip Bank1|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E2|221573|*M Long Term Fuel Trip Bank 2|eq (100*A/255)%|alm4096 Holden, obd-discover Silverado HD
5|7E2|221603|Transmission Temp (Not Fluid)|eq (A-40)*1.333333 °C|Torque GM set
5|7E2|22160D|Startup coolant temperature|eq A|gmtnation
5|7E2|221617|Desired idle airflow||gmtnation
5|7E2|22162B|Fan speed|eq A*16 rpm|gmtnation
5|7E2|22162F|Balance Rate (Cyl 1)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221630|Balance Rate (Cyl 2)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221631|Balance Rate (Cyl 3)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221632|Balance Rate (Cyl 4)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, AngryCaffeine Cavalier, alm4096 Holden and 1 more
5|7E2|221633|Balance Rate (Cyl 5)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|221634|Balance Rate (Cyl 6)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|221635|Balance Rate (Cyl 7)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|221636|Balance Rate (Cyl 8)|eq ((((A<8)+B)-32768)*0.15625)/10 -|Torque GM set, alm4096 Holden, obd2-dash
5|7E2|22163D|Desired Fuel Pressure|eq ((A*145/10)/100)kPsi|alm4096 Holden, obd2-dash
5|7E2|22163E|Actual Fuel Pressure|eq ((A*145/10)/100)kPSI|alm4096 Holden, obd2-dash
5|7E2|22163F|Desired fan speed||gmtnation
5|7E2|221641|Fan duty cycle (uncertain)|eq A/2.55 %|gmtnation
5|7E2|22165E|(no name published)||sierra-auto
5|7E2|2217AC|Transmission gear (guess)||sierra-auto
5|7E2|221904|Transmission pressure switch position||gmtnation
5|7E2|221920|Transmission select|eq bits|gmtnation, AngryCaffeine Cavalier
5|7E2|221921|Transmission range|eq bits|gmtnation
5|7E2|221949|Transmission Fluid Temp (GM Method 3)|eq (A-40)/0.75 °C|Torque GM set, sierra-auto
5|7E2|22194C|Gear selector position||gmtnation, obd-discover Silverado HD
5|7E2|22194F|Trans Fluid Temp (Primary)|eq A-40 °C|noddy VE Calais, obd-discover Silverado HD
5|7E2|221950|Trans Fluid Temp (Alt)|eq A-40 °C|noddy VE Calais
5|7E2|221951|Transmission range or pressure switch|eq bits|gmtnation, AngryCaffeine Cavalier, RealDash GM LS
5|7E2|221954|A/C clutch request|eq bit 4|gmtnation, AngryCaffeine Cavalier
5|7E2|221970|Lockup apply solenoid||gmtnation
5|7E2|221973|Tow/haul mode|eq bit 0|gmtnation
5|7E2|22197E|Tap shift buttons|eq bits 2, 3|gmtnation, obd-discover Silverado HD
5|7E2|221990|Transmission Oil Life|eq (A/255)*100 %|Torque GM set
5|7E2|221992|Last Shift Time|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 3 more
5|7E2|221993|1-2 Shift Time|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 2 more
5|7E2|221994|2-3 Shift Time|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 2 more
5|7E2|221995|3-4 Shift Time|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 2 more
5|7E2|221996|Last shift error|eq A/40 s|gmtnation
5|7E2|221997|1-2 Shift Error|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 1 more
5|7E2|221998|2-3 Shift Error|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 1 more
5|7E2|221999|3-4 Shift Error|eq A/40 Seconds|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 1 more
5|7E2|22199B|Current TAP cell||gmtnation
5|7E2|22199C|Unnamed on the forum||gmtnation
5|7E2|22199E|PC Solenoid Actual Current|eq A * 0.0195 Amps|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 1 more
5|7E2|22199F|PC Solenoid Reference Current|eq A * 0.0195 Amps|Torque GM set, AngryCaffeine Cavalier, noddy VE Calais and 1 more
5|7E2|2219DE|Engine Torque|eq (((A*256+B)*10/2)/10)ft/lbs|alm4096 Holden, GMT800 ScanGauge
5|7E2|221AD0|Transmission Overall Efficiency|eq A/2.55 %|Torque GM set
5|7E2|221AE9|Torque Converter Efficiency|eq A/2.55 %|Torque GM set, noddy VE Calais
5|7E2|221C43|(no name published)||VoltTracker
5|7E2|221C47|(no name published)||VoltTracker
5|7E2|22203F|*M Engine Torque|eq (((256*A)+B)/4)Nm|alm4096 Holden, obd-discover Silverado HD
5|7E2|222101|~Key in Ignition|eq Lookup(Bit(A:0)::0='NO':1='YES') Bit Lookup|AngryCaffeine Cavalier
5|7E2|22210F|Rear window state||gmtnation
5|7E2|222121|Steering wheel sensor|eq A/51 V|gmtnation
5|7E2|222124|Seen in logs, unnamed||gmtnation
5|7E2|22221C|Seen in logs, unnamed||gmtnation
5|7E2|2224B0|(no name published)||VoltTracker
5|7E2|223C08|Transfer case computer part number||gmtnation
5|7E2|223C0A|Transfer case computer operating system||gmtnation
5|7E2|223C0C|Transfer case computer calibration||gmtnation
5|7E2|223D03|Trans Gear Commanded|eq A Gear|noddy VE Calais
5|7E2|224051|ABS F/R L/R Wheel Speed|eq (A) km/hr|alm4096 Holden, VoltTracker
5|7E2|224054|(no name published)||VoltTracker
5|7E2|2240D4|(no name published)||VoltTracker
5|7E2|2240D7|(no name published)||VoltTracker
5|7E2|2240D9|(no name published)||VoltTracker
5|7E2|2240DB|(no name published)||VoltTracker
5|7E2|2240DD|(no name published)||VoltTracker
5|7E2|2240DF|(no name published)||VoltTracker
5|7E2|2240E1|(no name published)||VoltTracker
5|7E2|2240E9|(no name published)||VoltTracker
5|7E2|224106|Door lock status|eq bit 2|gmtnation, obd-discover Silverado HD
5|7E2|224181|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22419F|(no name published)||VoltTracker
5|7E2|2241A3|(no name published)||VoltTracker
5|7E2|2241A4|(no name published)||VoltTracker
5|7E2|2241B0|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|2241B1|(no name published)||VoltTracker
5|7E2|2241B2|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|2241B3|(no name published)||VoltTracker
5|7E2|2241B4|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|2241B5|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|2241B6|(no name published)||VoltTracker
5|7E2|2241E0|(no name published)||VoltTracker
5|7E2|2241EC|(no name published)||VoltTracker
5|7E2|224200|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|224240|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|224329|(no name published)||VoltTracker
5|7E2|22432A|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22432B|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22432C|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22433B|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22433C|(no name published)||VoltTracker
5|7E2|22433F|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|224349|(no name published)||VoltTracker
5|7E2|22434A|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22434B|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22434C|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22434F|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22435A|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22435F|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|22437E|(no name published)||VoltTracker
5|7E2|2243A6|(no name published)||VoltTracker
5|7E2|2243AF|(no name published)||VoltTracker
5|7E2|224501|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|224502|(no name published)||VoltTracker, obd-discover Silverado HD
5|7E2|2245F9|(no name published)||VoltTracker
5|7E2|22801E|Outside Temp Filtered|eq (((A-40)/8))C|alm4096 Holden
5|7E2|2282B5|(no name published)||VoltTracker
5|7E2|2282B7|(no name published)||VoltTracker
5|7E2|228334|(no name published)||VoltTracker
5|7E2|22C218|(no name published)||VoltTracker
5|7E2|22C901|(no name published)||VoltTracker
5|7E2|22F432|Fuel tank pressure|eq ((A*256)+B)*0.00003 psi|Torque GM set, alm4096 Holden
5|7E2|22FC30|Flex fuel spark (uncertain)||gmtnation
5|241|222122|BCM door DID candidate|eq bitmask unknown state|gm-c1xx-wican
5|243|224051|ABS Front Left Wheel Speed|eq A km/h|Torque GM set
5|243|224052|ABS Front Right Wheel Speed|eq A km/h|Torque GM set
5|243|224053|ABS Rear Right Wheel Speed|eq A km/h|Torque GM set
5|243|224054|ABS Rear Left Wheel Speed|eq A km/h|Torque GM set
"""

#: Service 22 items without a published name. Asked of the engine and the transmission computers.
UNNAMED = """\
0000 0001 0002 0003 0008 0009 000A 0011 0013 0018 0019 001C 001E 0020 0022 0023 002C 002D 0032 0034 0038 003C 003D
0040 0041 0043 0045 0047 0049 004A 004F 0050 0051 005B 0060 0061 0062 0063 0065 0067 006F 0080 008E 009E 00A0 00A4
00A6 00AA 00C0 00C3 00C7 00E0 1227 1228 1229 1234 1235 1236 1237 1238 1239 1296 1297 1299 12AB 12B5 12BC 12BD 12DA
12DE 12DF 12E0 12E7 12EF 12F0 12F5 12FF 1300 130E 130F 1310 1311 1312 1337 1354 1355 135C 135D 136B 136D 13B1 13B2
13B5 13C6 13C8 13E1 13E2 13E3 13E4 13F1 13F2 13F3 13F4 1400 1401 1402 1403 1404 1405 1406 1407 1410 1412 1413 1414
141B 141D 141E 1420 1421 144D 146A 146B 146C 146D 1478 1479 147B 147C 147F 1480 1481 1482 1484 1485 148C 1502 1503
150A 150D 150E 150F 1510 1511 151F 1520 1521 1522 1528 1529 152C 1539 153A 153B 153C 1551 1552 1553 1554 1555 1556
1557 1558 1559 155A 155B 155C 155D 155E 155F 1561 1563 1565 1566 1567 1568 1569 156A 156C 156D 156E 156F 1574 1575
1576 1577 1578 1579 157A 1582 195B 1A01 1A18 1A1F 1A26 1A2D 1A88 1AFB 1AFE 1B00 1B01 1B02 1B03 1B04 1B05 1B07 1B08
1B09 1B0A 1B0B 1B0E 1B0F 1B10 1B11 1B12 1B14 1B15 1B17 1B18 1B2A 1B31 1B32 1B33 1B34 1B35 1B36 1B3C 1B3D 1B3E 1B3F
1B40 1B41 1B9C 1B9D 1B9F 1BA0 1BA1 1BA2 1BA3 1BA4 1BA5 1BA6 1BA7 1BA8 1BA9 1BB1 1BB2 1BD8 1BD9 1BDA 1BEE 1BF1 1BF2
1BFE 2000 2001 2002 2003 2004 2005 2007 200B 200C 200E 200F 2010 2011 2012 2013 2014 2015 2016 2017 2018 2019 201A
201B 201C 201D 201E 201F 2022 2023 2024 2025 2026 2030 2031 2033 2034 2035 203A 203B 203C 203D 203E 2040 2049 204A
204B 204C 204D 2051 2052 2056 2057 2058 2059 205B 205C 205D 205E 205F 2060 2061 2062 2063 2064 2065 2066 2068 2069
206A 206B 206C 206D 206E 2079 207A 207B 207C 207D 207F 2080 2081 2082 2083 2084 2085 2086 2087 2088 2089 208A 208B
208C 208D 208E 208F 2090 2091 2092 2093 2094 2095 2096 2097 2098 2099 209A 209B 209C 209D 209E 209F 20A0 20A1 20A2
20A3 20A4 20A6 20A7 20A8 20AA 20D1 20D2 20D3 20D5 20D6 20D7 20D8 20E1 20EF 20FA 20FF 2300 2302 2303 2306 2307 2308
2309 231A 231B 231C 231D 231E 231F 2322 2323 2324 2325 2326 2327 2328 2329 232A 232B 2336 2337 2338 2339 233A 233B
233C 233E 233F 2340 2341 2342 2343 2346 2347 2348 2349 234A 234B 234D 234F 2353 2355 2356 2358 2359 235A 235B 235C
235D 235E 235F 2360 2361 2362 2365 2367 2368 2369 236A 236B 236C 236D 236E 236F 2370 2371 2372 2373 2374 2375 2376
2377 2378 2379 237A 237B 237C 237D 237E 237F 2380 2381 2382 2383 2384 2385 2386 2387 2388 2389 238A 238B 238C 238D
238E 238F 2390 2391 2392 2393 2394 2395 2396 2397 239A 23A0 23A1 23A5 23A6 23A7 23A8 23AF 23B0 23B1 23B2 23B3 23B4
23B5 23B6 23B7 23B8 23B9 23BA 23BB 23BC 23BD 23BE 23C5 23C9 23F3 23FA 23FB 23FC 23FD 23FE 23FF 2500 2501 2502 2503
2504 2505 2506 2507 250A 250B 250C 250D 250E 250F 2510 2511 2512 2513 2514 2515 2516 2517 2518 2519 251A 251B 251C
251D 251E 251F 2520 2521 2522 2523 2526 2527 2528 2529 252A 252B 252C 252D 252E 2535 2536 2538 253A 253B 253C 253D
253E 2546 2547 2549 254D 2550 2552 2553 2588 2599 259B 259E 25A0 25DA 25DB 25DC 25DD 25DE 25DF 25E0 25E1 25E2 25E3
25E4 25E5 25E6 25E7 25E8 25E9 25EA 25EB 25EC 25ED 25EE 25EF 25F0 25F1 25F2 25F3 25F4 25F5 25F6 25F7 25F8 25F9 25FA
25FB 25FC 25FD 25FE 25FF 2600 2601 2602 2603 2604 2605 2606 2607 2608 2609 260A 260B 260C 260D 260E 260F 2610 2611
2612 2613 2614 2615 2616 2617 2618 2619 261A 261B 261C 261D 261E 261F 2620 2621 2622 2623 2624 2625 2626 2627 2628
2629 262A 262B 262C 262D 262E 262F 2630 2631 2632 2633 2634 2635 2636 2637 2638 2639 263A 263B 263C 263D 263E 263F
2640 2641 2642 2643 2644 2645 2646 2647 2648 264A 264B 264D 266D 266E 2674 2675 2676 2695 2696 2697 2698 26BD 26BE
26BF 26C2 26C3 26C4 26FB 2931 2932 2935 2937 2940 2941 2942 2960 2961 2962 2963 2964 2965 2966 2967 29B2 29B3 29B4
29B5 3031 3040 3041 307E 3088 3089 308A 3210 321B 321F 3220 323B 323C 3339 333E 333F 334C 334F 3350 337C 3380 3381
3382 3383 3384 3385 3386 3387 338A 338B 338C 338D 338E 338F 3390 3391 3394 3395 3396 3397 3398 3399 339A 339B 339E
339F 33A0 33A1 33A2 33A3 33A4 33A5 33A6 33A7 33A8 33A9 33AA 33AB 33AC 33AD 33AE 33AF 33BA 33BC 33BD 33BE 33BF 33C0
33D2 33D3 33D4 33D5 33D6 33D7 33D9 33DB 33DD 33DE 33DF 33E0 33E1 33E2 33E3 33E4 33E5 33E7 33E8 33E9 353E 353F 355F
3574 3575 3576 3589 35AF 35B0 35B1 35B2 35B3 35B4 35B5 35B6 35B7 35B8 35BA 35BB 35BC 35BD 35BE 35BF 35C0 35C1 35C2
35C3 35C4 35C5 35C6 35C7 35C8 35C9 35D9 35DA 35DB 35DC 35DD 35DE 35DF 35E0 35E1 35E3 35E4 35E5 35E6 35E7 35E8 35E9
35EA 35EB 35EC 35ED 35EE 35EF 35F0 35F1 35F2 35F3 35F4 35F5 35F6 35F7 3A00 3A01 3A02 3A03 3A04 3A05 3A06 3A08 3A09
3A0A 3A10 3A11 3A12 3A13 3A14 4101 4102 4103 4104 4105 4107 4108 4109 410A 410D 410E 411F 4120 4122 4124 4125 4126
4127 412A 412B 4133 4134 4135 4136 4137 4138 4139 413A 413F 4145 4146 4147 4149 414A 414C 414D 4150 4151 4152 4153
4155 4156 4157 4159 415A 415B 415C 4161 416B 416C 416D 416E 4182 4183 4185 4198 41A2 41A5 41A6 41A7 41A8 41A9 41AA
41AB 41AC 41AD 41AE 41B7 41B8 41BA 41BB 41C0 41CB 41F2 41FD 41FF 4201 4202 4203 4204 4205 4207 4208 420B 420C 4211
4212 4213 4214 4215 4216 4217 4218 4219 421A 421C 421D 421E 4225 4226 4227 4229 422A 422B 422C 422D 422E 4230 4231
4232 4233 4234 4235 4236 4237 4238 4239 423A 423B 423D 423E 423F 4241 4243 4245 4246 4247 4248 4249 4252 4253 4255
4256 4257 4258 4259 425A 425B 425C 425D 425E 425F 4260 4261 4262 4263 4264 4265 427D 4294 4295 42AB 42CA 42CD 42D8
42D9 42DA 42EA 42EB 42ED 42EF 42F2 42F5 42F6 42F7 42F8 42F9 4301 4302 4303 4304 4305 4306 4307 430F 4310 4311 4312
4313 4314 4315 4322 4323 4324 4325 432D 4332 4333 4334 4335 4336 4337 4338 4339 433A 4348 434D 434E 4350 4351 4352
4353 4354 4357 4358 4359 435B 435C 435D 435E 436B 436C 436D 436F 4386 438B 438C 43B7 43B8 43B9 43BA 43C0 43C6 43C7
43C8 4417 4419 441B 441C 441D 4427 4430 4431 4432 4433 4434 4435 4436 4437 4438 4439 443A 443B 443C 443D 443E 443F
4440 4441 4461 4472 4475 447E 4480 4484 448D 448E 4495 44AD 44AE 44B5 44B6 44BF 44C0 44C1 44C2 44C3 44C4 44C6 44C7
44C9 44CB 44CC 44CD 44D0 44D2 44D3 44D4 44D5 44D6 44DA 44DB 44DC 44DD 44E3 44E4 44E6 44EB 44EC 44ED 44EE 44EF 44F0
44F1 44F2 44F3 44F4 44F5 44F6 44F7 44F8 44F9 44FA 44FB 44FC 44FD 44FE 44FF 4500 4503 4504 4505 450A 450B 4510 4511
451D 451E 451F 4521 4523 4524 4528 4551 4552 4553 4554 4555 456C 456D 456E 456F 4575 4582 4583 4584 4585 4586 4587
458B 458C 45F3 4642 4649 464A 464B 464C 464D 464E 464F 465F 466D 466E 466F 4670 4677 467A 467F 4680 4683 4684 4685
4687 4689 468A 4698 469D 46A1 46A4 46A5 46AB 46AC 46AD 46AE 46B4 46B5 46BC 46C5 46C9 46CA 4706 4715 4719 471B 471C
471F 4720 4722 4724 4725 4726 4727 4729 472C 472D 4730 4731 4732 4733 4734 4735 4736 4737 473F 4740 4741 4742 4743
4744 4745 479D 47B2 47B3 47B4 47B8 47BA 47BB 47BC 47BD 47BE 47BF 47C0 47C2 47C5 47C6 47C7 47C8 47C9 47CA 47CB 47CC
47CD 47E3 47F1 47F2 4900 4901 4904 4905 4906 490E 4913 4950 4952 495D 495F 4961 4962 4963 4964 4966 4967 4968 4969
496A 496C 4971 4972 4973 4974 4976 4977 4978 497A 497D 497F 498B 498F 4991 49A7 49F0 49F3 49F4 49F5 49F6 49F7 49F8
49F9 49FF 4C3E 4C40 4C41 4C42 4C4E 4C55 4C58 4C59 4C5D 4C93 4C9A 4C9C 4C9D 4CA4 4CA5 4CA9 4CAA 4CAB 4CAC 4CAD 4CB0
4CB1 4CDE 4CFF 4D30 4D31 4D34 4D35 4D4D 4D4E 4D53 4D58 4D5D 4D5E 4D5F 4D60 4D61 4D64 4D67 4D79 4D7C 4D81 4D87 4D94
4D9F 4DA2 4DA3 4DBC 4DBD 4DBF 4DC7 4DD0 4DDF 4DFC 4DFD 5002 5004 5008 500B 500F 5010 5012 5016 5018 501A 5026 5028
502B 502C 502E 5043 5044 5045 504A 504C 504E 504F 5054 5056 5058 505B 505D 505E 505F 5064 5065 5067 5068 506A 506C
506D 506E 506F 5073 5074 50A5 50A6 50F5 50F6 50F7 5200 5201 5202 5203 5204 5205 520D 5219 526B 5299 52AE 52B7 530B
5331 5340 5341 5367 5377 538D 539C 53A5 53A6 53A7 5503 5504 5505 5506 5514 5518 551A 551E 551F 5522 5567 55C8 55D9
55EC 55ED 55FB 5801 5802 5805 5806 5807 5808 5809 580A 580B 580C 588F 5890 58AE 58AF 58B3 58C4 58C5 58C8 58CA 58F0
58F1 58F2 58F3 58F5 58F7 58FA 58FB 58FC 58FD 58FE 58FF 5900 5903 5981 5982 5983 5984 5BBB 5BBC 5BBD 5BBE 5BC0 5BC1
5BC2 DA3B DA3C DA3D DA3E DA3F DA40 DA41 DA42 DA43 DA44 DA45 DA46 DA47 DA48 DA49 DA4A DA4B DA4C DA4D DA4E E001 E002
E003 E004 E005 E006 E007 E008 E009 E00A E00B E00C E00D E00E E010 F080 F085 F087 F095 F09A F09B F09C F09D F0CE F0DF
FD01 FD04 FD06 FD07 FD0C FD0F FD10 FD11 FD18 FD19 FD1C FD1D FD1E FD1F FD20 FD21 FD22 FD23 FD24 FD25 FD26 FD27 FD28
FD29 FD2A FD2B FD2C FD2D FD2E FD2F FD35 FD37 FD38 FD39 FD3A FD3B FD3C FD3D FD3E FD3F FD41 FD4A FD4B FD4C FD4D FD4E
FD4F FD51 FD52 FD53 FD54 FD55 FD56 FD57 FD58 FD59 FD5A FD5B FD5C FD5D FD5E FD5F FD60 FD61 FD67 FD6A FD6B FD6C FD6D
FD6E FD6F FD70 FD71 FD72 FD73 FD74 FD78 FD7A FD7B FD7F FD80 FD81 FD82 FD83 FD85 FD86 FE40 FE41 FE42 FE43 FE44 FE45
FE46 FE47 FE48 FE49 FE4A FE4B FE4C FE4D FE4E FE4F FE50 FE51 FE52 FE53 FE54 FE55 FE56 FE57 FE58 FE59 FE5A FE5B FE5C
FE5D FE5E FE5F FE60 FE61 FE62 FE63 FE64 FE65 FE66 FE67 FE68 FE69 FE6A FE6B FE6C FE6D FE6E FE6F FE70 FE71 FE72 FE73
FE74 FE75 FE76 FE77 FE78 FE79 FE7A FE7B FE7C FE7D FE7E FE7F FE80 FE81 FE82 FE83 FE84 FE85 FE86 FE87 FE88 FE89 FE8A
FE8B FE8C FE8D FE8E FE8F FE90 FE91 FECB
"""
#: The same, for items another list already has at the other computer.
UNNAMED_ENGINE = """\
194F 19A1 19D4 1B30 295A
"""
UNNAMED_TRANSMISSION = """\
0004 0006 0007 000B 000C 0010 002E 0030 0031 0033 0044 0046 005C 005E 009D 1232 1233 12D9 131F 135F 136C 13AF 148D
150C 1523 153E 2006 2020 205A 2067 2070 2072 20D4 20E3 20EE 20F3 20F7 20F8 20F9 2301 2320 2321 232C 2344 2345 2364
2366 239B 3035 3039 303A 303B 304B 3201 328A 328B 328D 3298 3318 448F 4DC0
"""
