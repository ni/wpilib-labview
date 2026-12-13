

#ifdef _WIN32
#define EXPORT_FUNC __declspec(dllexport) __cdecl
#ifndef _WIN64
#pragma pack(push, 1)
#endif
#elif defined(__linux__) || defined(__APPLE__)
#define EXPORT_FUNC
#endif


#define __STDC_LIMIT_MACROS
#include <stdint.h>
#include <cstdint>
#include "extcode.h"
#include "status_code.h"
#include "FRCpropIDs.h.h"
// #include "udrefnumexports.h" internal header

// CTRE headers .. if they existm otherwise made up prototypes


// parameter IDs, or propertyIDs were adopted from REV since they were implemented first.
// They are being used as a base class propID, but haven't renamed stuff or abstracted it yet.


#if defined(_WIN32) && defined(_M_ARM64)


extern "C" int32 LV_CTRETalonSetAttribute(c_Talon_handle hdl, c_Talon_ConfigParameter id, void *ptr) {
	(void)hdl;
	(void)id;
	(void)ptr;
	return -1;
}

extern "C" int32 LV_CTRETalonGetAttribute(c_Talon_handle hdl, c_Talon_ConfigParameter id, void *ptr) {
	(void)hdl;
	(void)id;
	(void)ptr;
	return -1;
}

#else

extern "C"
{

// used for get property
struct ReturnValues {
	double outValue,
	unsigned int unitsKey,
	char* units,
	double hwtimestampSeconds,
	double swtimestampSeconds,
	double ecutimestampSeconds,
	int error;
	}

// used to identify a property
struct SignalValues {
	char* network; // wasn't in prev version, assume canBusName
	unsigned int devicehash;
	unsigned int spn;
	}





extern "C" int32 LV_CTRETAlonSetAttribute(c_Talon_handle hdl, c_Talon_ConfigParameter id, void *ptr) {
	int32 revErr = OK;
	int32_t i32Val;
	uint32_t u32Val;
	float f32Val;
	uint8_t boolVal;

	if(!hdl || !ptr) {
		DbgPrintf("failed ");
		return mgArgErr; // need to map
	}


	// this property directly maps to a common property, so use the above table
	if(id <= kDetachedEncoderDeviceID ) { // better with a sentinel
			DbgPrintf("SET id %d", id);
		switch(paramInfo[id].type) {
			default:
			case kUnused:
			// debug printing, return error
			revErr = INVALID_PARAM_VALUE;
			DbgPrintf("SET unknown or default");
			break;

			case kInt32:
			i32Val = *(int32*)ptr;
			revErr = c_Spark_SetParameterInt32(hdl, id, i32Val);
			DbgPrintf("SET i32 %d", i32Val);
			break;

			case kUint32:
					u32Val = *(uInt32*)ptr;
			revErr = c_Spark_SetParameterUint32(hdl, id, u32Val);
			DbgPrintf("SET u32 %d", u32Val);
			break;

			case kFloat32:
					f32Val = *(float*)ptr;
			revErr = c_Spark_SetParameterFloat32(hdl, id, f32Val);
			DbgPrintf("SET f32 %f", f32Val);

			break;

			case kBool:
					boolVal = *(int8*)ptr;
			revErr = c_Spark_SetParameterBool(hdl, id, boolVal);
			DbgPrintf("SET bool %d", boolVal);

			break;
		}

	}
	else { // property wraps other function calls or aggregates multiple properties into a cluster
		int32 slotOfst = 0;

		DbgPrintf("SET compound %d", id);
		switch(static_cast<int32>(id)) {
			case 0x200: { // VoltageCompensation -- Spark Voltage Compensation.ctl
				vCompType *vc = (vCompType*)ptr;
				LV_REVSparkSetAttribute(hdl, c_Spark_kVoltageCompensationMode, &(vc->mode));
				LV_REVSparkSetAttribute(hdl, c_Spark_kCompensatedNominalVoltage, &(vc->nominal));
			}
			break;
			case 0x205: {// FollowerModeInfo	-- cluster {2, "Leader CAN ID"=uL, "Inverted"=bool}
				followType *follow = (followType*)ptr;

							// c_ctre_phoenix6_RequestControlFollower()
				LV_REVSparkSetAttribute(hdl, c_Spark_kFollowerModeLeaderId, &(follow->leader));
				LV_REVSparkSetAttribute(hdl, c_Spark_kFollowerModeIsInverted, &(follow->invert));
			}
			break;

			case 0x217: { // EncoderPositionValue
				float32 pos = *(float32*)ptr;
				revErr =  c_Spark_SetEncoderPosition(hdl, pos);
			}
			break;
			case 0x220: { // AltEncoderPositionValue
				float32 pos = *(float32*)ptr;
				revErr =  c_Spark_SetAltEncoderPosition(hdl, pos);
			}
			break;

			case 0x213: // PIDF_3
				slotOfst ++;
			case 0x20f: // PIDF_2
				slotOfst ++;
			case 0x20b: // PIDF_1
				slotOfst ++;
			case 0x207: { // PIDF_0	-- cluster { 4, "kP" = fD, "kI" = fD, "kD"=fD, "kF"=fD }
				PIDFType *tune = (PIDFType*)ptr;
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kP_0 + slotOfst*8), &(tune->kP));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kI_0 + slotOfst*8), &(tune->kI));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kD_0 + slotOfst*8), &(tune->kD));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kV_0 + slotOfst*8), &(tune->kF));
			}
			break;

			case 0x214: // PIDOutRng_3
				slotOfst ++;
			case 0x210: // PIDOutRng_2
				slotOfst ++;
			case 0x20C: // PIDOutRng_1
				slotOfst ++;
			case 0x208: { // PIDOutRng_0	-- cluster { 2, "min" = fD, "max" = fD }
				PIDRngType *rng = (PIDRngType*)ptr;
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kOutputMin_0 + slotOfst*8), &(rng->min));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kOutputMax_0 + slotOfst*8), &(rng->max));
			}
			break;

			case 0x215: // PIDAdv_3
				slotOfst ++;
			case 0x211: // PIDAdv_2
				slotOfst ++;
			case 0x20D: // PIDAdv_1
				slotOfst ++;
			case 0x209: { // PIDAdv_0	-- { 4, "i Zone" = fD, "max I Accum" = fD, "d Filter"=fD, "error Limit"=fD }
				PIDAdvType *adv = (PIDAdvType*)ptr;
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kIZone_0 + slotOfst*8), &(adv->iZone));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kIMaxAccum_0 + slotOfst*2), &(adv->maxI));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kDFilter_0 + slotOfst*8), &(adv->dFilter));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kAllowedClosedLoopError_0 + slotOfst*2), &(adv->errLimit));
			}
			break;

			case 0x216: // PIDModel_3
				slotOfst ++;
			case 0x212: // PIDModel_2
				slotOfst ++;
			case 0x20E: // PIDModel_1
				slotOfst ++;
			case 0x20a: { // PIDModel_0	-- cluster { 5, "kS" = fD, "kA" = fD, "kG"=fD, "kCos"=fD, "Cos Ratio"=fD }
				PIDMdlType *model = (PIDMdlType*)ptr;
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kS_0 + slotOfst*5), &(model->kS));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kA_0 + slotOfst*5), &(model->kA));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kG_0 + slotOfst*5), &(model->kG));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kCos_0 + slotOfst*5), &(model->kCos));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kCosRatio_0 + slotOfst*5), &(model->kCosRatio));
			}
			break;
			case 0x225: // MAXMotionConfig_3
				slotOfst ++;
			case 0x224: // MAXMotionConfig_2
				slotOfst ++;
			case 0x223: // MAXMotionConfig_1
				slotOfst ++;
			case 0x222: { // MAXMotionConfig_0	-- cluster {5, "Cruise Velocity"=fD, "Accel Limit"=fD, "Jerk Limit"=fD, "Goal Error"=fD, "Mode"=uL}
				MAXCfgType *mmCfg = (MAXCfgType*)ptr;
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionCruiseVelocity_0 + slotOfst*5), &(mmCfg->vel));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionMaxAccel_0 + slotOfst*5), &(mmCfg->accel));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionMaxJerk_0 + slotOfst*5), &(mmCfg->jerk));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionAllowedProfileError_0 + slotOfst*5), &(mmCfg->goal));
				LV_REVSparkSetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionPositionMode_0 + slotOfst*5), &(mmCfg->mode));
			}
			break;

			default:
			revErr = static_cast<int32>(rev::REVLibError::kParamInvalidID);
			break;
		}
	}

	return revErr;
}





extern "C" int32 LV_CTRETalonGetAttribute(c_Talon_handle hdl, c_Talon_ConfigParameter id, void *ptr) {
	int32 revErr = kOk;
	int32_t i32Val;
	uint32_t u32Val;
	float f32Val;
	uint8_t boolVal;

	if(!hdl || !ptr) {
		DbgPrintf("failed ");
		return mgArgErr; // need to map
	}

	// this property directly maps to a REV property, so use the above table
	if(id <= kDetachedEncoderDeviceID ) { // better with a sentinel
		DbgPrintf("get id %d", id);



		// for valid propID, we want to retrieve the encoded ID from refnum, spn from the table, and call
		// int32_t c_ctre_phoenix6_get_signal(uint32_t arg1, void *arg2, void *arg3, const CStr arg4, uint8_t arg5, double arg6);
		SignalValues sigVal = {hdl->//busname, hdl->//encID, paramInfo[id].spn};
		ReturnValues rtnVal;
		int status = c_ctre_phoenix6_get_signal(1, &sigVal, &rtnVal, busName, wait, timeout);
		switch(paramInfo[id].type) {
			default:
			case kUnused:
			// debug printing, return error ???
			revErr = INVALID_PARAM_VALUE;
			DbgPrintf("get default or unused");
			break;

			case kInt32:
			revErr = c_Spark_GetParameterInt32(hdl,id, &i32Val);
			*(int32*)ptr = i32Val;
			DbgPrintf("get i32 %d", i32Val);
			break;

			case kUint32:
			revErr = c_Spark_GetParameterUint32(hdl, id, &u32Val);
			*(uInt32*)ptr = u32Val;
			DbgPrintf("get u32 %d", u32Val);
			break;

			case kFloat32:
			revErr = c_Spark_GetParameterFloat32(hdl, id, &f32Val);
			*(float*)ptr = f32Val;
			DbgPrintf("get f32 %f", f32Val);
			break;

			case kBool:
			revErr = c_Spark_GetParameterBool(hdl, id, &boolVal);
			*(int8*)ptr = boolVal;
			DbgPrintf("get bool %d", boolVal);
			break;

		}
	}
	else { // property wraps other function calls or aggregates multiple properties into a cluster

#if 1
	c_Spark_PeriodicStatus0 status0;
	c_Spark_PeriodicStatus1 status1;
	c_Spark_PeriodicStatus2 status2;
	c_Spark_PeriodicStatus3 status3;
	c_Spark_PeriodicStatus4 status4;
	c_Spark_PeriodicStatus5 status5;
	int32 slotOfst = 0;


	DbgPrintf("get compount %d ", id);
	switch(static_cast<int32>(id)) {
		case 0x200: { // VoltageCompensation -- Spark Voltage Compensation.ctl
			vCompType *vc = (vCompType*)ptr;
			LV_REVSparkGetAttribute(hdl, c_Spark_kVoltageCompensationMode, &(vc->mode));
			LV_REVSparkGetAttribute(hdl, c_Spark_kCompensatedNominalVoltage, &(vc->nominal));
		}
		break;

		case 0x201: // MotorOutputCurrent
		// 1780 signal
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(float32*)ptr = status0.current;
		break;

		case 0x202: // MotorTemperature
		 // 1782 signal
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(float32*)ptr = status0.motorTemperature;
			break;

		case 0x203: // MotorBusVoltage
				 // 1780 signal
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(float32*)ptr = status0.voltage;
			break;

		case 0x204: // MotorAppliedOutput
		// 1823 signal
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(float32*)ptr = status0.appliedOutput;
		break;

		case 0x205: {// FollowerModeInfo	-- cluster {2, "Leader CAN ID"=uL, "Inverted"=bool}
			followType *follow = (followType*)ptr;
			// c_ctre_phoenix6_RequestControlFollower()
			LV_REVSparkGetAttribute(hdl, c_Spark_kFollowerModeLeaderId, &(follow->leader));
			LV_REVSparkGetAttribute(hdl, c_Spark_kFollowerModeIsInverted, &(follow->invert));
		}
		break;


		// REV pidf slots are 8 propIds apart, different from LV attrIDs
		case 0x213: // PIDF_3
			slotOfst ++;
		case 0x20f: // PIDF_2
			slotOfst ++;
		case 0x20b: // PIDF_1
			slotOfst ++;
		case 0x207: { // PIDF_0	-- cluster { 4, "kP" = fD, "kI" = fD, "kD"=fD, "kF"=fD }
			PIDFType *tune = (PIDFType*)ptr;
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kP_0 + slotOfst*8), &(tune->kP));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kI_0 + slotOfst*8), &(tune->kI));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kD_0 + slotOfst*8), &(tune->kD));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kV_0 + slotOfst*8), &(tune->kF));
		}
		break;

		case 0x214: // PIDOutRng_3
			slotOfst ++;
		case 0x210: // PIDOutRng_2
			slotOfst ++;
		case 0x20C: // PIDOutRng_1
			slotOfst ++;
		case 0x208: { // PIDOutRng_0	-- cluster { 2, "min" = fD, "max" = fD }
			PIDRngType *rng = (PIDRngType*)ptr;
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kOutputMin_0 + slotOfst*8), &(rng->min));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kOutputMax_0 + slotOfst*8), &(rng->max));
		}
		break;

		case 0x215: // PIDAdv_3
			slotOfst ++;
		case 0x211: // PIDAdv_2
			slotOfst ++;
		case 0x20D: // PIDAdv_1
			slotOfst ++;
		case 0x209: { // PIDAdv_0	-- { 4, "i Zone" = fD, "max I Accum" = fD, "d Filter"=fD, "error Limit"=fD }
			PIDAdvType *adv = (PIDAdvType*)ptr;
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kIZone_0 + slotOfst*8), &(adv->iZone));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kIMaxAccum_0 + slotOfst*2), &(adv->maxI));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kDFilter_0 + slotOfst*8), &(adv->dFilter));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kAllowedClosedLoopError_0 + slotOfst*2), &(adv->errLimit));
		}
		break;

		case 0x216: // PIDModel_3
			slotOfst ++;
		case 0x212: // PIDModel_2
			slotOfst ++;
		case 0x20E: // PIDModel_1
			slotOfst ++;
		case 0x20a: { // PIDModel_0	-- cluster { 5, "kS" = fD, "kA" = fD, "kG"=fD, "kCos"=fD, "Cos Ratio"=fD }
			PIDMdlType *model = (PIDMdlType*)ptr;
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kS_0 + slotOfst*5), &(model->kS));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kA_0 + slotOfst*5), &(model->kA));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kG_0 + slotOfst*5), &(model->kG));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kCos_0 + slotOfst*5), &(model->kCos));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kCosRatio_0 + slotOfst*5), &(model->kCosRatio));
		}
		break;

		case 0x217: // EncoderPositionValue
		// 1786 signal or 1790 or maybe 1847
			revErr =  c_Spark_GetPeriodicStatus2(hdl, &status2);
			*(float32*)ptr = status2.primaryEncoderPosition;
		break;

		case 0x218: // EncoderVelocityValue
		 		// 1785 signal or 1789 or maybe 1846
			revErr =  c_Spark_GetPeriodicStatus2(hdl, &status2);
			*(float32*)ptr = status2.primaryEncoderVelocity;
		break;

		case 0x22B: // DutyCyclePositionValue
		// 1953
			revErr =  c_Spark_GetPeriodicStatus5(hdl, &status5);
			*(float32*)ptr = status5.dutyCycleEncoderPosition;
		break;

		case 0x22C: // DutyCycleVelocityValue
		// 1952
			revErr =  c_Spark_GetPeriodicStatus5(hdl, &status5);
			*(float32*)ptr = status5.dutyCycleEncoderVelocity;
		break;

		case 0x219: // LimitSwitchFwdValue
		// 1773
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(uInt8*)ptr = status0.hardForwardLimitReached;
		break;

		case 0x21a: // LimitSwitchRevValue
		// 1774
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(uInt8*)ptr = status0.hardReverseLimitReached;
		break;

		case 0x21b: // SoftLimitForwardValue
		// 1942
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(uInt8*)ptr = status0.softForwardLimitReached;

		break;

		case 0x21c: // SoftLimitReverseValue
		// 1943
			revErr =  c_Spark_GetPeriodicStatus0(hdl, &status0);
			*(uInt8*)ptr = status0.softReverseLimitReached;
		break;

		case 0x21d: // AnalogPositionValue
		// ctre phoenix doesn't support
			revErr =  c_Spark_GetPeriodicStatus3(hdl, &status3);
			*(float32*)ptr = status3.analogPosition;
		break;

		case 0x21e: // AnalogVelocityValue
				// ctre phoenix doesn't support
			revErr =  c_Spark_GetPeriodicStatus3(hdl, &status3);
			*(float32*)ptr = status3.analogVelocity;
		break;

		case 0x21f: // AnalogVoltageValue
				// ctre phoenix doesn't support
			revErr =  c_Spark_GetPeriodicStatus3(hdl, &status3);
			*(float32*)ptr = status3.analogVoltage;
		break;

		case 0x220: // AltEncoderPositionValue
		// maybe 2427
			revErr =  c_Spark_GetPeriodicStatus4(hdl, &status4);
			*(float32*)ptr = status4.externalOrAltEncoderPosition;
		break;

		case 0x221: // AltEncoderVelocityValue
		// maybe 2605
			revErr =  c_Spark_GetPeriodicStatus4(hdl, &status4);
			*(float32*)ptr = status4.externalOrAltEncoderVelocity;
		break;

		case 0x225: // MAXMotionConfig_3
			slotOfst ++;
		case 0x224: // MAXMotionConfig_2
			slotOfst ++;
		case 0x223: // MAXMotionConfig_1
			slotOfst ++;
		case 0x222: { // MAXMotionConfig_0	-- cluster {5, "Cruise Velocity"=fD, "Accel Limit"=fD, "Jerk Limit"=fD, "Goal Error"=fD, "Mode"=uL}
			MAXCfgType *mmCfg = (MAXCfgType*)ptr;
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionCruiseVelocity_0 + slotOfst*5), &(mmCfg->vel));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionMaxAccel_0 + slotOfst*5), &(mmCfg->accel));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionMaxJerk_0 + slotOfst*5), &(mmCfg->jerk));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionAllowedProfileError_0 + slotOfst*5), &(mmCfg->goal));
			LV_REVSparkGetAttribute(hdl, (c_Spark_ConfigParameter)(c_Spark_kMAXMotionPositionMode_0 + slotOfst*5), &(mmCfg->mode));
		}
		break;

		case 0x226: { // MotorFaults	-- other, Motor Type, Sensor, CAN, Temp, GateDrv, Esc EEProm, Firmware
			MotorFaultsType *faults = (MotorFaultsType*)ptr;
			revErr =  c_Spark_GetPeriodicStatus1(hdl, &status1);
			faults->other = status1.otherFault;
			faults->type = status1.motorTypeFault;
			faults->sensor = status1.sensorFault;
			faults->can = status1.canFault;
			faults->temp = status1.temperatureFault;
			faults->gateDrv = status1.drvFault;
			faults->escEEProm = status1.escEepromFault;
			faults->firmware = status1.firmwareFault;
		}
		break;
		case 0x227: { // MotorStickyFaults -- "<vilib>:REV Custom Controls\Spark Faults2.ctl"
			MotorFaultsType *faults = (MotorFaultsType*)ptr;
			revErr =  c_Spark_GetPeriodicStatus1(hdl, &status1);
			faults->other = status1.otherStickyFault;
			faults->type = status1.motorTypeStickyFault;
			faults->sensor = status1.sensorStickyFault;
			faults->can = status1.canStickyFault;
			faults->temp = status1.temperatureStickyFault;
			faults->gateDrv = status1.drvStickyFault;
			faults->escEEProm = status1.escEepromStickyFault;
			faults->firmware = status1.firmwareStickyFault;
		}
		break;

		case 0x228: { // MotorWarnings -- Brownout, overCurrent, EscEEProm, Ext EEProm, Sensor, Stall, Has Reset, Other
			MotorWarnType *warn = (MotorWarnType*)ptr;
			revErr =  c_Spark_GetPeriodicStatus1(hdl, &status1);
			warn->brown = status1.brownoutWarning;
			warn->over = status1.overcurrentWarning;
			warn->escEEProm = status1.escEepromWarning;
			warn->ext = status1.extEepromWarning;
			warn->sensor = status1.sensorWarning;
			warn->stall = status1.stallWarning;
			warn->hasReset = status1.hasResetWarning;
			warn->other = status1.otherWarning;
		}
		break;

		case 0x229: { // MotorStickyWarnings -- Brownout, overCurrent, EscEEProm, Ext EEProm, Sensor, Stall, Has Reset, Other
			MotorWarnType *warn = (MotorWarnType*)ptr;
			revErr =  c_Spark_GetPeriodicStatus1(hdl, &status1);
			warn->brown = status1.brownoutStickyWarning;
			warn->over = status1.overcurrentStickyWarning;
			warn->escEEProm = status1.escEepromStickyWarning;
			warn->ext = status1.extEepromStickyWarning;
			warn->sensor = status1.sensorStickyWarning;
			warn->stall = status1.stallStickyWarning;
			warn->hasReset = status1.hasResetStickyWarning;
			warn->other = status1.otherStickyWarning;
		}
		break;

		case 0x22A: { // MotorDetails	-- CANID, MajorVers, MinorVers, Type, InputMode, ProdID, kV, PolePairs, CommutationAdv
			MotorDetailsType *details = (MotorDetailsType*)ptr;
			LV_REVSparkGetAttribute(hdl, c_Spark_kCANID, &(details->can));
			LV_REVSparkGetAttribute(hdl, c_Spark_kDeviceMajorVersion, &(details->major));
			LV_REVSparkGetAttribute(hdl, c_Spark_kDeviceMinorVersion, &(details->minor));
			LV_REVSparkGetAttribute(hdl, c_Spark_kMotorType, &(details->type));
			LV_REVSparkGetAttribute(hdl, c_Spark_kInputMode, &(details->mode));
			LV_REVSparkGetAttribute(hdl, c_Spark_kProductId, &(details->prod));
			LV_REVSparkGetAttribute(hdl, c_Spark_kMotorKv, &(details->kV));
			LV_REVSparkGetAttribute(hdl, c_Spark_kPolePairs, &(details->pairs));
			LV_REVSparkGetAttribute(hdl, c_Spark_kCommutationAdvance, &(details->adv));
		}
		break;
		default:
		// debugprintf or other, and return error ???
		revErr = static_cast<int32>(rev::REVLibError::kParamInvalidID);
		break;
		}
#endif
	}

	return revErr;
}
}


#if defined(_WIN32) && !defined(_WIN64)
#pragma pack(pop)
#endif

#endif









