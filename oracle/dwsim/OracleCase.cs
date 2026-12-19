// DWSIM oracle regeneration driver (experimental).
//
// v1 proves headless DWSIM operation in CI: a naphtha-range surrogate feed
// (real database compounds) through a heater + flash vessel, results exported
// as JSON. The assay-grade fixture (pseudo-compound feed + DistillationColumn)
// is the next iteration. API usage follows DWSIM.Automation.Tests.CSharp
// (oldAPI/newAPI/distColumn), which runs against this exact codebase.
using System;
using System.IO;
using System.Linq;
using DWSIM.Interfaces.Enums.GraphicObjects;
using DWSIM.Thermodynamics.Streams;
using DWSIM.UnitOperations.Streams;
using DWSIM.UnitOperations.UnitOperations;

class OracleCase
{
    [STAThread]
    static int Main(string[] args)
    {
        var outDir = args.Length > 0 ? args[0] : "out";
        Directory.CreateDirectory(outDir);

        var interf = new DWSIM.Automation.Automation3();
        var sim = interf.CreateFlowsheet();

        sim.AddCompound("n-heptane");
        sim.AddCompound("n-octane");
        sim.AddCompound("n-nonane");

        var feed = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 50, 50, "FEED");
        var hot = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 150, 50, "HOT");
        var vapor = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 250, 20, "VAPOR");
        var liquid = (MaterialStream)sim.AddObject(ObjectType.MaterialStream, 250, 80, "LIQUID");
        var duty = sim.AddObject(ObjectType.EnergyStream, 100, 90, "DUTY");
        var heater = (Heater)sim.AddObject(ObjectType.Heater, 100, 50, "FURNACE");
        var flash = (Vessel)sim.AddObject(ObjectType.Vessel, 200, 50, "FLASH");

        // Flowsheet-level auto-connect (old API pattern): -1 picks the port.
        sim.ConnectObjects(feed.GraphicObject, heater.GraphicObject, -1, -1);
        sim.ConnectObjects(heater.GraphicObject, hot.GraphicObject, -1, -1);
        sim.ConnectObjects(duty.GraphicObject, heater.GraphicObject, -1, -1);
        sim.ConnectObjects(hot.GraphicObject, flash.GraphicObject, -1, -1);
        sim.ConnectObjects(flash.GraphicObject, vapor.GraphicObject, -1, -1);
        sim.ConnectObjects(flash.GraphicObject, liquid.GraphicObject, -1, -1);

        sim.CreateAndAddPropertyPackage("Peng-Robinson (PR)");

        // 27.78 kg/s of a 40/40/20 wt% naphtha surrogate, 320 K, 400 kPa.
        feed.SetTemperature(320.0);
        feed.SetPressure(400000.0);
        feed.SetMolarFlow(110.9 + 97.3 + 43.3);           // mol/s, consistent with below
        feed.SetOverallCompoundMolarFlow("n-heptane", 110.9);
        feed.SetOverallCompoundMolarFlow("n-octane", 97.3);
        feed.SetOverallCompoundMolarFlow("n-nonane", 43.3);

        heater.CalcMode = Heater.CalculationMode.OutletTemperature;
        heater.OutletTemperature = 643.0;

        interf.CalculateFlowsheet2(sim);

        double dutyKw = heater.DeltaQ.GetValueOrDefault();
        double dutyKwAlt = Convert.ToDouble(duty.GetType().GetProperty("EnergyFlow")?.GetValue(duty));
        double vaporKgS = Convert.ToDouble(vapor.GetMassFlow());
        double liquidKgS = Convert.ToDouble(liquid.GetMassFlow());
        double vaporT = Convert.ToDouble(vapor.GetTemperature());

        var json = string.Join("\n", new[]
        {
            "{",
            "  \"generator\": \"dwsim 9.0.5 headless smoke\",",
            $"  \"heater_duty_kw\": {dutyKw},",
            $"  \"heater_duty_kw_energystream\": {dutyKwAlt},",
            $"  \"vapor_flow_kg_s\": {vaporKgS},",
            $"  \"liquid_flow_kg_s\": {liquidKgS},",
            $"  \"vapor_T_K\": {vaporT},",
            "  \"note\": \"smoke run; assay-grade fixture regen is a follow-up\"",
            "}"
        });
        File.WriteAllText(Path.Combine(outDir, "dwsim_smoke.json"), json + "\n");
        Console.WriteLine(json);
        return 0;
    }
}
