<?php
// Чужая связь восстанавливается по сырому снимку, даже если WPML отфильтровал old_tt_ids.
define('ABSPATH',__DIR__);define('ARRAY_A','ARRAY_A');
function add_action(...$a){}
function add_filter(...$a){}
function do_action(...$a){}
function wp_cache_delete(...$a){}
function wp_update_term_count(...$a){}
function get_post_type($id){return 'product';}
function apply_filters(...$a){return 'pt';}
function is_wp_error($v){return false;}
function rf_term_audit_write(...$a){$GLOBALS['audit'][]=$a;}
class WPML_Terms_Translations {static function set_object_terms_action(...$args){$GLOBALS['original'][]=$args;}}
class DB {
 public $term_taxonomy='tt',$term_relationships='tr',$prefix='wp_';
 public $rows=[133=>7],$snapshots=[],$missing=false,$fail=false;
 function prepare($q,...$a){return [$q,$a];}
 function get_var($q){return count($this->snapshots)>0?1:0;}
 function get_results($q,$f){$r=[];ksort($this->rows);foreach($this->rows as $id=>$order)$r[]=['term_taxonomy_id'=>$id,'term_order'=>$order];return $r;}
 function get_row($q,$f){$id=$q[1][0];return ['term_id'=>$id,'lang'=>$id===133?'pt':'es','trid'=>884];}
 function get_col($q){return $this->missing?[]:[133];}
 function query($q){
  if(is_string($q)){
   if(str_starts_with($q,'START')||str_starts_with($q,'SAVEPOINT'))$this->snapshots[]=$this->rows;
   elseif(str_starts_with($q,'ROLLBACK')){$this->rows=end($this->snapshots);if($q==='ROLLBACK')array_pop($this->snapshots);}
   elseif(str_starts_with($q,'COMMIT')||str_starts_with($q,'RELEASE'))array_pop($this->snapshots);
   return 1;
  }
  [$sql,$a]=$q;
  if(str_starts_with($sql,'DELETE')){
   preg_match('/NOT IN \(([^)]+)\)/',$sql,$match);$ids=isset($match[1])?array_map('intval',explode(',',$match[1])):[];
   $this->rows=array_intersect_key($this->rows,array_flip($ids));
  }elseif(str_starts_with($sql,'INSERT')){
   if($this->fail){$this->fail=false;return false;}
   $this->rows[$a[1]]=$a[2];
  }
  return 1;
 }
}
$wpdb=new DB();$original=[];$audit=[];
require __DIR__.'/../wordpress/rf-import-attribute-integrity.php';
function check($condition){if(!$condition)throw new RuntimeException('Ошибка защиты языковых групп');}
function wp_set_object_terms($id,$terms,$tax,$append=false){
 rf_import_capture_relationships($id,$terms,$tax);
 $GLOBALS['wpdb']->rows=array_fill_keys($terms,7);
 return rf_import_preserve_term_groups_on_save($id,$terms,$terms,$tax,$append,[]);
}
wp_set_object_terms(7,[233],'pa_running');
check($wpdb->rows===[133=>7]&&!$original&&!$wpdb->snapshots);
$wpdb->missing=true;
try{wp_set_object_terms(7,[233],'pa_running');throw new Exception('Save should fail');}
catch(RuntimeException $e){check(str_contains($e->getMessage(),'translation'));}
check($wpdb->rows===[133=>7]&&!$wpdb->snapshots);
$wpdb->missing=false;$wpdb->fail=true;
try{wp_set_object_terms(7,[233],'pa_running');throw new Exception('SQL failure should fail');}
catch(RuntimeException $e){check(str_contains($e->getMessage(),'restore'));}
check($wpdb->rows===[133=>7]&&!$wpdb->snapshots);
wp_set_object_terms(7,[133],'pa_running');check(count($original)===1);
echo "Editor raw snapshot, missing translation and SQL rollback passed\n";
