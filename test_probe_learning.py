import sqlite3,tempfile,unittest
from probe_learning import SCHEMA,WINDOW,advance,train,encode,validated_decide,balanced_probes
from cloud_engine import Engine
from strategies import EVOLUTION_POOL,Quote
from wide_markets import portable,parent
from test_swarm import snapshot
from test_wide_markets import row,report

class ProbeLearningTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:");self.db.executescript(SCHEMA);self.i=0
        self.key=("quote-drift","wide",.004);self.encoded=encode(self.key)
    def tearDown(self):self.db.close()
    def samples(self,begin,n,step=400,gross=.03,net=.02,cost=.009):
        for i in range(n):
            self.i+=1;t=begin+i*step
            self.db.execute("insert into probe_learning_samples values (?,?,?,?,?,?,?,?,?,?,?)",
                (self.i,t+1,t+20,t,*[self.key[0],"DOGE",self.key[1],self.key[2]],gross,net,cost))
    def test_two_sequential_windows_and_frozen_forecast(self):
        t=4*WINDOW
        self.samples(t-30000,40,700)
        r=advance(self.db,t)
        self.assertIn(self.encoded,r["forecasts"]);self.assertEqual(r["qualified"],[])
        self.samples(t+100,20)
        self.assertEqual(advance(self.db,t+1000),r)
        r1=advance(self.db,t+WINDOW)
        self.assertTrue(r1["previous_review"][self.encoded]["passed"]);self.assertEqual(r1["qualified"],[])
        self.samples(t+WINDOW+100,20)
        r2=advance(self.db,t+2*WINDOW)
        self.assertIn(self.encoded,r2["qualified"])
        q=Quote(99.99,100.01,100,100)
        self.assertTrue(validated_decide(q,.004,.0003,self.key,r2,as_of=t+2*WINDOW)[0])
        self.assertFalse(validated_decide(q,.004,.0003,self.key,r2,as_of=t+2*WINDOW-1)[0])
        self.assertFalse(validated_decide(q,.004,.0003,self.key,r2,as_of=t+3*WINDOW)[0])
        # Missing interval invalidates consecutive authorization.
        self.assertEqual(advance(self.db,t+4*WINDOW)["qualified"],[])
    def test_late_freeze_and_negative_holdout(self):
        t=4*WINDOW;self.samples(t-30000,40,700)
        self.samples(t+100,10)
        r=advance(self.db,t+5000)
        self.samples(t+5100,12,350,gross=-.01,net=-.02)
        after=advance(self.db,t+WINDOW)
        score=after["previous_review"][self.encoded]
        self.assertEqual(score["clusters"],12)
        self.assertFalse(score["passed"]);self.assertEqual(after["qualified"],[])
    def test_funded_data_not_in_probe_table(self):
        self.db.execute("create table cost_observations(gross_mid_return real)")
        self.db.executemany("insert into cost_observations values (?)",[(.5,)]*100)
        self.assertEqual(train(self.db,4*WINDOW),{})
    def test_balanced_probes_and_cold_funded_gate(self):
        probes=balanced_probes(EVOLUTION_POOL,256)
        self.assertEqual(len({s.id for s in probes}),256)
        self.assertEqual(len({parent(s) for s in probes}),21)
        self.assertEqual(sum(portable(s) for s in probes),54)
        with tempfile.TemporaryDirectory() as p:
            e=Engine(p,"synthetic_test",expanded=True,cost_screen=True,probe_validation=True)
            for i in range(24):
                t=100+i*30
                rows=[row("DOGE/GBP",t,100*(1+.001*i)),row("LINK/GBP",t,100*(1+.001*i))]
                for x in rows:x["bid_size"]=20000*(1.15**i)
                rr=report(t,rows)
                r=e.process(t,snapshot(),broad_report=rr)
            self.assertEqual(sum(a.entries for a in e.agents),0)
            self.assertGreater(r["probe_learning"]["observations"],0)
            self.assertEqual(r["probe_learning"]["qualified"],[])
            self.assertGreater(r["cost_gate"]["blocked"],0)
            e.db.close()

if __name__=="__main__":unittest.main()
